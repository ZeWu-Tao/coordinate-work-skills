"""Set up a Feishu CLI profile and let the employee approve OAuth once."""

import argparse
import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path
from urllib.parse import urlsplit

import local
from bootstrap import tool_env
from feishu_setup import collect, valid_pair
from local import cli, execute, output, run

CONFIG = local.ROOT / "assets" / "private" / "feishu-app.json"


def credentials():
    """Prefer an explicitly provisioned file. Reuse local CLI profiles without it."""
    external = os.getenv("COORDINATE_WORK_FEISHU_CONFIG")
    source = Path(external).expanduser() if external else CONFIG
    try:
        if not source.is_absolute() or source.is_symlink() or source.parent.is_symlink():
            raise ValueError
        if not external and not source.exists():
            return None, None
        c = json.loads(source.read_text(encoding="utf-8-sig"))
        if not valid_pair(c["APP_ID"], c["APP_SECRET"]):
            raise ValueError
        return c["APP_ID"], c["APP_SECRET"]
    except (OSError, KeyError, ValueError, TypeError):
        raise RuntimeError("飞书配置路径或内容有误，请检查本机私有配置，不要发送密钥。") from None


def check_app(info):
    expected, _ = credentials()
    if (
        not info.get("appId")
        or (expected and info["appId"] != expected)
        or info.get("brand", "feishu") != "feishu"
    ):
        raise RuntimeError("当前飞书配置与公司应用不匹配。请运行 feishu_auth.py prepare。")


def profiles():
    data = execute(cli("lark-cli") + ["profile", "list"])
    if not isinstance(data, list) or any(
        not isinstance(p, dict) or not p.get("name") for p in data
    ):
        raise RuntimeError("飞书配置列表格式不兼容，请先检查 CLI 版本。")
    return data


def choose(requested="", create=False, entry=None, enter_app=False):
    app, secret = credentials()
    rows = profiles()
    existing = [p for p in rows if p.get("appId") and p.get("brand", "feishu") == "feishu"]
    if create and entry and not requested and (enter_app or (not app and not existing)):
        entered, secret = collect(entry)
        if app and app != entered:
            raise RuntimeError("填写的应用与公司预置应用不符，未更换应用。")
        app = entered
        rows = profiles()
    matches = [
        p
        for p in rows
        if p.get("appId")
        and (not app or p["appId"] == app)
        and p.get("brand", "feishu") == "feishu"
    ]
    if requested:
        matches = [p for p in matches if p["name"] == requested]
        if not matches:
            raise RuntimeError("指定配置未绑定本公司应用。请先不带 --profile 运行 prepare。")
    if len(matches) > 1:
        raise RuntimeError("有多个飞书配置，请核实公司和本人后用 --profile 指定。")
    if matches:
        name = matches[0]["name"]
        cli("lark-cli", name)
        return name, False
    if not app or not secret:
        raise RuntimeError("没有找到飞书配置，请由助手运行 feishu_setup.py 打开本机填写页。")
    if not create:
        raise RuntimeError("尚未接入公司应用，请先执行 feishu_auth.py prepare。")
    occupied = {p["name"] for p in rows}
    if any(p.get("appId") == app for p in rows):
        raise RuntimeError("公司应用已存在，但品牌配置异常。请核实，未覆盖。")
    name = "coordinate-work"
    if name in occupied:
        name = next(
            f"coordinate-work-{i}"
            for i in range(2, len(rows) + 3)
            if f"coordinate-work-{i}" not in occupied
        )
    base = cli("lark-cli")
    if "--app-secret-stdin" not in local.help_text(base + ["profile", "add"]):
        raise RuntimeError("此版本不支持从标准输入创建飞书配置，请先更新 CLI。")
    # Never put the secret in argv, logs, agent input, environment or workspace files.
    try:
        p = subprocess.run(
            base
            + [
                "profile",
                "add",
                "--name",
                name,
                "--brand",
                "feishu",
                "--app-id",
                app,
                "--app-secret-stdin",
            ],
            input=(secret + "\n").encode(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=tool_env(),
            timeout=60,
            check=False,
        )
        failed = p.returncode != 0
    except subprocess.TimeoutExpired:
        failed = True
    saved = [x for x in profiles() if x["name"] == name and x.get("appId") == app]
    if not saved:
        raise RuntimeError("未确认飞书配置写入，请检查系统凭据存储权限和 CLI 版本。")
    check_app(saved[0])
    if failed:
        raise RuntimeError("配置已出现，但命令没有正常结束。重新执行 prepare 核验，不要重复添加。")
    return name, True


def grant(profile, scopes, qr=None):
    if not scopes:
        raise ValueError("没有可申请的文档权限，请检查公司应用的用户权限。")
    args = cli("lark-cli", profile) + ["auth", "login", "--scope", " ".join(scopes), "--json"]
    if qr and (
        qr.is_absolute()
        or ".." in qr.parts
        or qr.suffix != ".png"
        or qr.exists()
        or qr.is_symlink()
        or Path.cwd().resolve() not in qr.resolve().parents
        or local.ROOT in qr.resolve().parents
    ):
        raise ValueError("二维码请用当前私有临时目录下尚未存在的相对 PNG 路径。")
    # The CLI keeps the device code internally and polls in this same process.
    with subprocess.Popen(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        env=tool_env(),
    ) as proc:
        timer = threading.Timer(60, proc.kill)
        timer.daemon = True
        timer.start()
        try:
            first = proc.stdout.readline(65536)
            timer.cancel()
            try:
                event = json.loads(first)
                url = event["verification_uri_complete"]
                uri = urlsplit(url)
                ttl = max(1, min(1800, int(event["expires_in"])))
                _, secret = credentials()
                if (
                    event.get("event") != "device_authorization"
                    or uri.scheme != "https"
                    or not uri.hostname
                    or not (uri.hostname == "feishu.cn" or uri.hostname.endswith(".feishu.cn"))
                    or uri.username is not None
                    or uri.password is not None
                    or re.search(r"[\s\\<>\x00-\x1f]", url)
                    or (secret and secret in url)
                ):
                    raise ValueError
            except (ValueError, TypeError, AttributeError, KeyError):
                raise RuntimeError(
                    "未收到有效的飞书授权链接，请检查应用权限、设备授权和网络。"
                ) from None
            report = {"需要本人确认": url, "有效秒数": ttl}
            if qr:
                try:
                    r = subprocess.run(
                        cli("lark-cli", profile) + ["auth", "qrcode", url, "--output", str(qr)],
                        env=tool_env(),
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=12,
                        check=False,
                    )
                    if not r.returncode and qr.is_file():
                        qr.chmod(0o600)
                        report["二维码"] = str(qr.resolve())
                except (OSError, subprocess.TimeoutExpired):
                    pass
            print(json.dumps(report, ensure_ascii=False), flush=True)
            try:
                rest, _ = proc.communicate(timeout=ttl + 25)
            except subprocess.TimeoutExpired:
                raise RuntimeError("飞书授权等待超时，先检查当前登录状态再发起。") from None
            if proc.returncode:
                raise RuntimeError("授权未完成或只批准了部分权限，重新检查状态，勿自动重复申请。")
            try:
                status = json.loads(rest)
            except ValueError:
                status = {}
            return not isinstance(status, dict) or status.get("refresh_token_issued") is not False
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()


def main(argv=None, *, setup=False):
    import access

    p = argparse.ArgumentParser(description=__doc__)
    if setup:
        p.set_defaults(action="login")
    else:
        p.add_argument("action", choices=["prepare", "login", "status"])
    pick = p.add_mutually_exclusive_group()
    pick.add_argument("--profile", default="", help="已确认的本机配置名称")
    pick.add_argument("--enter-app", action="store_true", help="已有其他应用时，另外填写公司应用")
    entry = p.add_mutually_exclusive_group()
    entry.add_argument(
        "--codex-panel",
        dest="entry",
        action="store_const",
        const="codex",
        help="让 Agent 在当前 Codex 会话右侧打开本机填写页",
    )
    entry.add_argument(
        "--browser",
        dest="entry",
        action="store_const",
        const="browser",
        help="无 Codex 面板能力时自动打开系统浏览器",
    )
    entry.add_argument(
        "--no-open",
        dest="entry",
        action="store_const",
        const="link",
        help="只打印本机填写页链接，供明确指定手动打开时使用",
    )
    entry.add_argument(
        "--terminal",
        dest="entry",
        action="store_const",
        const="terminal",
        help="只在员工亲自操作的本地交互终端输入",
    )
    p.set_defaults(entry="codex" if os.getenv("CODEX_THREAD_ID") else "browser")
    p.add_argument("--edit", action="store_true", help="同时准备新建、编辑文档和上传等常用写权限")
    p.add_argument("--qr", type=Path, help="额外生成一次性登录二维码，使用相对路径")
    a = p.parse_args(argv)
    profile, added = choose(a.profile, a.action != "status", a.entry, a.enter_app)
    id_state = execute(cli("lark-cli", profile) + ["auth", "status", "--json"])
    check_app(id_state)
    user = id_state.get("identities", {}).get("user") or {}
    account, granted = None, set()
    if user.get("openId"):
        try:
            account, granted = access.feishu(profile)
        except RuntimeError:
            if user.get("tokenStatus") == "valid":
                raise RuntimeError(
                    "已有登录，但未通过在线验证，请检查网络、身份和企业策略。"
                ) from None
    try:
        plan = access.plan(profile, granted, a.edit)
    except RuntimeError:
        raise RuntimeError(
            "已找到本机配置，但无法读取飞书权限。请核查企业应用、密钥和网络，不要重置其他账号。"
        ) from None
    missing = plan["可合并申请"]
    output(
        {
            "profile": profile,
            "本地配置": "已创建" if added else "已复用",
            "本人已验证": bool(account),
            "常用权限待授权": missing,
            "已授权数": len(plan["已授权"]),
        }
    )
    sys.stdout.flush()
    if a.action != "login" or (account and not missing):
        return
    can_refresh = grant(profile, missing, a.qr)
    current, scopes = access.feishu(profile)
    if account and account["feishu_open_id"] != current["feishu_open_id"]:
        raise RuntimeError("扫码人与原账号不一致，请核对当前身份，不要沿用旧记忆。")
    remaining = sorted(set(missing) - scopes)
    output(
        {
            "本人已验证": True,
            "仍缺权限": remaining,
            "刷新提醒": "" if can_refresh else "请管理员核查凭证自动刷新设置",
        }
    )
    if remaining:
        raise SystemExit(2)


if __name__ == "__main__":
    if os.name != "nt":
        os.umask(0o077)
    run(main)
