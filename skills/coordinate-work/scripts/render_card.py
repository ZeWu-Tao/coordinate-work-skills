#!/usr/bin/env python3
"""Render the approved read-only card. Inputs are data, never raw HTML."""

import argparse
import html
import json
import re
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit
from uuid import uuid4

import memory
from local import ROOT, run, scrub

STYLES = {
    "blue": ("proposed", "circle-plus"),
    "green": ("existing", "circle-check"),
    "amber": ("pending", "clock"),
    "gray": ("neutral", "layers"),
    "red": ("risk", "triangle-alert"),
}
HEAD = {
    "任务": "clipboard-list",
    "查重": "copy",
    "派单": "clipboard-check",
    "建议": "users",
    "群聊": "messages-square",
    "会议": "mic",
    "周报": "calendar-days",
    "权限": "key-round",
}


def text(s):
    if not isinstance(s, str) or not s.strip():
        raise ValueError("标题、短标签和正文需为非空字符串。")
    return html.escape(scrub(s.strip()), quote=True)


def style(t):
    if t not in STYLES:
        raise ValueError("颜色值须为 blue、green、amber、gray 或 red。")
    return STYLES[t]


def icon(name):
    return f'<i data-lucide="{name}" aria-hidden="true"></i>'


def fragment(item):
    if isinstance(item, str):
        return text(item)
    if not isinstance(item, dict):
        raise TypeError("元信息须为短文本或带文字的 HTTPS 链接。")
    label, url = text(item["text"]), item.get("url", "")
    if not url:
        return label
    u = urlsplit(url)
    sensitive = {
        "token",
        "access_token",
        "refresh_token",
        "authorization",
        "bearer",
        "code",
        "authcode",
        "device_code",
        "user_code",
        "secret",
        "password",
        "x-amz-signature",
        "signature",
        "sign",
        "ticket",
    }
    if (
        u.scheme != "https"
        or not u.hostname
        or u.username is not None
        or u.password is not None
        or re.search(r"[\s\\<>\x00-\x1F]", url)
        or any(k.lower() in sensitive for k, _ in parse_qsl(u.query, keep_blank_values=True))
        or any(k.lower() in sensitive for k, _ in parse_qsl(u.fragment, keep_blank_values=True))
        or scrub(url) != url
    ):
        raise ValueError("链接含有不安全字符或临时凭据。请换成已验证的稳定 HTTPS 链接。")
    return f'<a href="{text(url)}" target="_blank" rel="noopener noreferrer">{label}</a>'


def render(payload):
    kind = payload["kind"]
    if kind not in HEAD:
        raise ValueError("请指定模式：" + "、".join(HEAD))
    title = text(payload["title"])
    tone = style(payload.get("tone", "blue"))[0]
    rows = payload["rows"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("至少提供一行信息。")

    def row(r):
        cls, ico = style(r.get("color", "blue"))
        lead = "<b>" + text(r["lead"]) + "</b>　" if r.get("lead") else ""
        metadata = r.get("meta", [])
        if not isinstance(metadata, list):
            raise TypeError("meta 必须是数组。")
        bits = "".join("<span>" + fragment(m) + "</span>" for m in metadata)
        meta = f'<div class="meta">{bits}</div>' if bits else ""
        return (
            f'<div class="task"><span class="tag {cls}">{icon(ico)}{text(r["label"])}</span>'
            f"<div>{lead}{fragment(r['text'])}</div>{meta}</div>"
        )

    panels = []
    for p in payload.get("panels", []):
        emphasis = p.get("highlight", False)
        cls = "extra" if emphasis else "common"
        symbol = icon("plus" if emphasis else "equal")
        panels.append(
            f'<div class="{cls}"><div class="eyebrow">{symbol}{text(p["title"])}</div>{text(p["text"])}</div>'
        )
    if len(panels) > 2:
        raise ValueError("最多两个对照区。")
    note = payload.get("note") or {}
    badge = payload.get("badge")
    options = memory.values("卡片") if (Path.cwd() / memory.SECTION / "卡片.md").is_file() else {}
    params = {
        "DENSITY": {"紧凑": "compact", "宽松": "airy"}.get(options.get("密度"), "regular"),
        "ACCENT": {"青": "teal", "紫": "purple"}.get(options.get("强调色"), "blue"),
        "ID": "team-" + uuid4().hex[:12],
        "TITLE": title,
        "TONE": tone,
        "ICON": icon(HEAD[kind]),
        "BADGE": f'<span class="hold {tone}">{text(badge)}</span>' if badge else "",
        "ROWS": "\n".join(row(r) for r in rows),
        "PANELS": '<div class="contrast">' + "".join(panels) + "</div>" if panels else "",
        "NOTE": f"<footer>{icon('lightbulb')}<div><b>{text(note['label'])}</b>{text(note['text'])}</div></footer>"
        if note
        else "",
    }
    template = (ROOT / "assets/card.html").read_text(encoding="utf-8")
    return re.sub(r"@@([A-Z]+)@@", lambda m: params[m[1]], template)


def save(payload, path):
    dest = Path(path).resolve()
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*\.html", dest.name) or ROOT in dest.parents:
        raise ValueError("卡片请写到技能目录外的新文件，使用小写英文和连字符命名。")
    content = render(payload)
    if len(content.encode("utf-8")) > 990000:
        raise ValueError("请分组或精简卡片。")
    dest.parent.mkdir(exist_ok=True, parents=True)
    with dest.open("x", encoding="utf-8") as f:
        dest.chmod(0o600)
        f.write(content)
    return str(dest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="JSON 文件，或 - 读标准输入")
    parser.add_argument("output", help="当前会话中尚不存在的 .html 文件")
    a = parser.parse_args()
    data = (
        json.load(sys.stdin)
        if a.input == "-"
        else json.loads(Path(a.input).read_text(encoding="utf-8"))
    )
    print(save(data, a.output))


if __name__ == "__main__":
    run(main)
