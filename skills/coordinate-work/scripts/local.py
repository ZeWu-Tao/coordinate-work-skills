"""Common CLI transport. Only report selected data, never credentials."""

import datetime as dt
import functools
import json
import re
import subprocess
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

from bootstrap import find, tool_env

ROOT = Path(__file__).resolve().parents[1]
CFG = {}
TZ = None


def output(data):
    print(json.dumps(data, ensure_ascii=False, separators=(",", ":")))


def now():
    return dt.datetime.now().astimezone(TZ).replace(microsecond=0)


def load():
    import memory

    global TZ
    CFG.clear()
    CFG.update(memory.binding())
    TZ = timezone(memory.values("身份")["时区"])


def timezone(name):
    if name in ("本机", "local"):
        return None
    if re.fullmatch(r"[+-]\d{2}:\d{2}", name):
        return dt.datetime.strptime(name, "%z").tzinfo
    return ZoneInfo(name)


@functools.lru_cache(None)
def cli(tool, profile=""):
    if (
        not isinstance(profile, str)
        or profile.startswith("-")
        or any(c in profile for c in "\r\n,")
    ):
        raise ValueError("需要唯一的账号配置")
    return [find(tool)] + (["--profile", profile] if profile else [])


def roster(day):
    import memory

    return memory.roster(day)


def run(main, bound=False):
    try:
        if bound:
            load()
        main()
    except (
        OSError,
        ValueError,
        RuntimeError,
        TypeError,
        IndexError,
        KeyError,
        AttributeError,
    ) as exc:
        print("未完成 " + scrub(exc)[:260], file=sys.stderr)
        raise SystemExit(1)


def scrub(value):
    """Reduce accidental disclosure. Callers still review before quoting."""
    s = str(value or "")
    s = re.sub(r"\(mention://[^)]*\)", "", s)
    s = re.sub(
        r"(?i)(?:密码|口令|验证码|账号|password|secret|token|bearer|api[-_ ]?key|cookie)[\s:：=]{1,6}[^\s，。；]+",
        "[已隐藏]",
        s,
    )
    s = re.sub(r"(?<!\d)1[3-9]\d{9}(?!\d)|(?<!\d)\d{17}[\dxX](?!\d)", "[号码]", s)
    s = re.sub(r"(?i)\b(?:mediaId|fileId)\s*[:=]\s*[^)\s]+", "附件", s)
    s = re.sub(
        r"(?i)https?://[^\s)]*[?&](?:access_token|signature|device_code|authcode|security-token|x-amz-signature)=[^\s)]*",
        "[临时链接]",
        s,
    )
    return s


def help_text(cmd):
    try:
        result = subprocess.run(
            [*cmd, "--help"],
            stdin=subprocess.DEVNULL,
            env=tool_env(),
            capture_output=True,
            text=True,
            encoding="utf8",
            errors="replace",
            timeout=15,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("读取本机命令参数超时") from None
    if result.returncode:
        raise RuntimeError("请核对此版本 CLI 的可用命令")
    return result.stdout + "\n" + result.stderr


def execute(cmd, raw=False, timeout=40, *, input_text=None):
    try:
        r = subprocess.run(
            cmd,
            text=True,
            capture_output=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL if input_text is None else None,
            input=input_text,
            check=False,
            env=tool_env(),
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError:
        raise RuntimeError(f"找不到 {Path(cmd[0]).name}，请检查本机 CLI。") from None
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{Path(cmd[0]).name} 请求超时，未确认结果。") from None
    if r.returncode != 0:
        info = r.stderr + "\n" + r.stdout
        scopes = sorted(set(re.findall(r"\b[a-z_]+:[a-z_.]+:(?:read|readonly|retrieve)\b", info)))
        reason = "可能缺少读取权限 " + " ".join(scopes) if scopes else "检查登录、权限和命令参数"
        raise RuntimeError(f"{Path(cmd[0]).name} 返回 {r.returncode}，{reason}。")
    if raw:
        # Multica sends successful auth summaries to stderr on some desktop builds.
        return "\n".join(
            line
            for line in (r.stdout + "\n" + r.stderr).splitlines()
            if line.strip().startswith(("Server:",))
        )
    try:
        parsed = json.loads(r.stdout)
    except ValueError:
        raise RuntimeError("CLI 没有返回可识别的 JSON，不能据此判定没有数据。") from None
    if isinstance(parsed, dict) and (parsed.get("ok") is False or parsed.get("success") is False):
        raise RuntimeError("CLI 报告失败，请检查当前身份和范围。")
    return parsed
