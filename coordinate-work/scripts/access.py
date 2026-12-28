"""Verify live identities and minimal real reads. Never log raw auth output."""

import argparse
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

import local
from feishu_auth import check_app, choose
from local import cli, execute, output, run, scrub

FIELDS = (
    "self",
    "user_id",
    "profile",
    "server",
    "web",
    "workspace",
    "workspace_id",
    "slug",
    "ding_profile",
    "ding_user",
    "organization",
    "feishu_profile",
    "feishu_user",
    "feishu_app",
    "feishu_open_id",
)
READ = """search:docs:read docx:document:readonly docs:document.content:read
docs:doc:readonly docs:document.media:download drive:file:download drive:drive:readonly drive:drive.metadata:readonly wiki:wiki:readonly
wiki:node:read wiki:node:retrieve wiki:space:read wiki:space:retrieve sheets:spreadsheet.meta:read sheets:spreadsheet:readonly sheets:spreadsheet:read
base:app:read base:table:read base:field:read base:view:read base:record:read
bitable:app:readonly minutes:minutes:readonly minutes:minutes.transcript:read""".split()
EDIT = """docx:document:create docx:document:write_only docx:document
sheets:spreadsheet:write_only sheets:spreadsheet:create base:record:create base:record:update
docs:document.media:upload drive:file:upload wiki:node:create base:app:create""".split()


def site(url):
    u = urlsplit(url)
    if (
        u.scheme != "https"
        or not u.hostname
        or u.username is not None
        or u.password is not None
        or u.query
        or u.fragment
        or re.search(r"[\s\\]", url)
    ):
        raise ValueError("请核对企业服务与网页的稳定 HTTPS 地址")
    return url.rstrip("/")


def validate(v):
    if set(v) != set(FIELDS):
        raise ValueError("账号信息不完整，请重新核验三个平台")
    for key, value in v.items():
        if (
            not isinstance(value, str)
            or "\n" in value
            or "\r" in value
            or (key not in ("profile", "feishu_profile") and not value.strip())
        ):
            raise ValueError("账号字段异常 " + key)
    for key in ("server", "web"):
        site(v[key])
    if not re.fullmatch(r"[\w.-]+", v["slug"]) or v["slug"] in (".", ".."):
        raise ValueError("工作区标识需核实")
    return v


def require_same(expected, actual):
    if expected and any(expected.get(k) != v for k, v in actual.items()):
        raise RuntimeError("当前身份、组织或工作区与本地记录不符，先核实账号，未沿用旧配置。")
    return actual


def multica(profile="", workspace="", web="", expected=None):
    base = cli("multica", profile)
    status = execute(base + ["auth", "status"], raw=True)
    match = re.search(r"(?im)^\s*Server:\s*(\S+)", status)
    if not match:
        raise RuntimeError("请在正确的 Multica 企业配置下登录")
    server = site(match[1])
    if expected:
        require_same(expected, dict(server=server))
    me = execute(base + ["user", "profile", "get", "--output", "json"])
    uid, name = me["id"], me["name"]
    if expected:
        require_same(expected, dict(user_id=uid, self=name))
    ws = execute(base + ["workspace", "list", "--output", "json"])
    match = [w for w in ws if not workspace or workspace in (w.get("slug"), w.get("id"))]
    if len(match) != 1:
        raise ValueError(
            "请用 --workspace 指定一个工作区，候选 " + "、".join(str(w["slug"]) for w in ws[:20])
        )
    w = match[0]
    account = dict(
        self=name,
        user_id=uid,
        server=server,
        web=site(web or server),
        workspace=w["name"],
        slug=w["slug"],
        workspace_id=w["id"],
        profile=profile,
    )
    return require_same(expected, account)


def ding(profile="", expected=None):
    v = execute(cli("dws", profile) + ["auth", "status", "--format", "json"])
    if not v.get("authenticated") or not v.get("corp_id") or not v.get("user_id"):
        raise RuntimeError("请用本人企业账号登录钉钉")
    return require_same(
        expected,
        dict(
            ding_profile=f"{v['corp_id']}:{v['user_id']}",
            ding_user=v["user_name"],
            organization=v["corp_name"],
        ),
    )


def feishu(profile="", expected=None):
    v = execute(cli("lark-cli", profile) + ["auth", "status", "--verify", "--json"])
    check_app(v)
    u = v["identities"].get("user") or {}
    if not u.get("verified") or not u.get("openId"):
        raise RuntimeError("飞书未验证本人身份，请检查登录和用户授权")
    scopes = u.get("scope") or []
    account = dict(
        feishu_user=u["userName"],
        feishu_profile=profile,
        feishu_app=v["appId"],
        feishu_open_id=u["openId"],
    )
    return require_same(expected, account), set(
        scopes.split() if isinstance(scopes, str) else scopes
    )


def plan(profile, granted, edit):
    v = execute(cli("lark-cli", profile) + ["auth", "scopes", "--json"])
    check_app(v)
    allowed = v["userScopes"]
    if isinstance(allowed, str):
        allowed = allowed.split()
    if not isinstance(allowed, list) or not all(isinstance(x, str) for x in allowed):
        raise ValueError("需按本机版本核对飞书可用权限")
    candidates = set(READ + (EDIT if edit else []))
    return {
        "可合并申请": sorted(candidates.intersection(allowed).difference(granted)),
        "已授权": sorted(candidates.intersection(granted)),
        "提示": "候选范围需与实际读写命令核对，不在列表中的权限请检查应用配置。",
    }


def check(args, expected=None):
    details, account = {}, {}
    for service in ("multica", "dws", "lark-cli"):
        try:
            if service == "multica":
                v = multica(args.multica_profile, args.workspace, args.app_url, expected)
                a = cli(service, v["profile"]) + ["--workspace-id", v["workspace_id"]]
                execute(a + ["project", "list", "--output", "json"])
                details[service] = {
                    "本人": v["self"],
                    "工作区": v["workspace"],
                    "服务": v["server"],
                }
            elif service == "dws":
                v = ding(args.ding_profile, expected)
                d = execute(
                    cli(service, v["ding_profile"])
                    + ["chat", "+chat-list", "--page-size", "1", "-f", "json"]
                )
                if d.get("failedCount") or d.get("partial"):
                    raise RuntimeError("钉钉会话列表读取不完整")
                details[service] = {"本人": v["ding_user"], "组织": v["organization"]}
            else:
                if not expected and not args.feishu_profile:
                    args.feishu_profile, _ = choose()
                v, scopes = feishu(args.feishu_profile, expected)
                base = cli(service, v["feishu_profile"])
                query = (
                    ["docs", "+fetch", "--doc", args.document, "--scope", "outline"]
                    if args.document
                    else ["drive", "+search", "--query", "工作统筹连接检查", "--page-size", "1"]
                )
                execute(
                    base
                    + query
                    + ["--as", "user"]
                    + ([] if args.document else ["--format", "json"])
                )
                details[service] = {
                    "本人": v["feishu_user"],
                    "已验证": "文档目录" if args.document else "检索",
                    "已授权的候选权限数": len(scopes.intersection(READ + EDIT)),
                }
            account.update(v)
        except (OSError, RuntimeError, KeyError, TypeError, AttributeError, ValueError) as exc:
            details[service] = {"待处理": scrub(exc)[:240]}
    output(details)
    if any("待处理" in d for d in details.values()):
        raise SystemExit(2)
    return validate(account)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["profiles", "check", "verify", "scopes"])
    p.add_argument("--workspace", default="")
    p.add_argument("--multica-profile", default="")
    p.add_argument("--ding-profile", default="")
    p.add_argument("--feishu-profile", default="")
    p.add_argument("--app-url", default="")
    p.add_argument("--document", help="用户指定的飞书文档，可代替检索测试")
    p.add_argument("--edit", action="store_true")
    p.add_argument("--save", type=Path)
    a = p.parse_args()
    if a.action == "profiles":
        directory = Path.home() / ".multica/profiles"
        output(
            {
                "multica": sorted(
                    d.name for d in directory.iterdir() if d.is_dir() and not d.is_symlink()
                )
                if directory.is_dir()
                else [],
                "其他": ["dws profile list", "lark-cli profile list"],
            }
        )
        return
    if a.action == "scopes":
        a.feishu_profile, _ = choose(a.feishu_profile)
        try:
            _, granted = feishu(a.feishu_profile)
        except (KeyError, ValueError, RuntimeError):
            granted = set()
        output(plan(a.feishu_profile, granted, a.edit))
        return
    expected = None
    if a.action == "verify":
        import memory

        expected = memory.binding()
        a.multica_profile, a.workspace, a.app_url = (
            expected[k] for k in ("profile", "workspace_id", "web")
        )
        a.ding_profile, a.feishu_profile = expected["ding_profile"], expected["feishu_profile"]
    account = check(a, expected)
    if a.save:
        if local.ROOT in a.save.resolve().parents:
            raise ValueError("账号记录不能写入 Skill")
        with os.fdopen(
            os.open(a.save, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf8"
        ) as f:
            json.dump(account, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    run(main)
