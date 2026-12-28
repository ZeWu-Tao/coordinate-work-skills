#!/usr/bin/env python3
"""Offline check. Findings are human review prompts, not permission to publish."""

import argparse
import re
from pathlib import Path

from local import output, run, scrub

CHECKS = (
    (
        "移除人名与分工，改用负责人、订阅或评论",
        r"负责人|主责|执行人|协作人|指派|订阅人|抄送|关注人|分工|跟进人|由.{1,15}(?:负责|处理|推进|跟进|开发|交付)|\S{2,8}负责|@|mention://",
    ),
    (
        "日期和排期请移到字段，复核是否为固定业务条件",
        r"今天|今日|昨天|明天|明日|昨日|本周|下周|周[一二三四五六日天]|下月|月底|本月|\d{1,2}\s*月\s*\d{1,2}\s*[日号]?|\d{4}[-./]\d{1,2}[-./]\d{1,2}|\b\d{1,2}:\d\d|截止[日到时]?|交付时间|排期|开始日期|上线时间|预计完成",
    ),
    (
        "优先级、状态及阻塞请放平台字段和真实任务关系",
        r"优先级|紧急程度|暂缓|被.{1,30}阻塞|等待.{0,18}完成|当前状态|^状态|进行中|待办|受阻|审核中|评审中",
    ),
    (
        "禁止把进度写入正文，请追加到原任务评论",
        r"已(?:经)?(?:合入|合并|提交|推送|完成|上线|发布|交付|部署|提测|修复|解决|联调|自测)|(?:今天|昨天|今日|昨日|前天|本周|最新|目前|当前|阶段|工作)(?:工作)?进[展度]|进[展度][：:]|(?:自测|测试|回归|联调|验证)(?:全部)?通过|待联调|待复测|待验证|进度记录|完成了|做完了|修好了|(?:当前|目前|进度|已完成).{0,8}\d+[%％]|工作日志|工作日报",
    ),
    ("使用短句、列表、加粗和链接即可", r"^#{1,6}\s|^\|.*\||<[/a-zA-Z]|^\s*~{3}"),
)


def review(body, title=None, names=()):
    out = []

    def note(num, item):
        out.append({"line": num, "review": item})

    if not body.strip():
        note(1, "缺少需求或验收说明")
    if title is not None and (not title.strip() or len(title) > 36 or "\n" in title):
        note(0, "标题请直接写主题和动作，过长时精简")
    plain = 0
    for num, original in enumerate([title or ""] + body.splitlines()):
        if scrub(original) != original or re.search(
            r"(?i)(?:[?&](?:sign|token|code|ticket|auth|signature)=|mul_[\w-]{10,}|https?://[^/ ]+@)",
            original,
        ):
            note(num, "检查并移除敏感信息或临时链接")
        line = re.sub(r"https?://[^\s)]+", "", original)
        line = re.sub(r"^[\s>*-]+", "", line.replace("**", "")).strip()
        if num:
            plain += len(line)
        if any(n.strip() and n.strip() in line for n in names):
            note(num, "内容出现已知参与人，请移到对应字段")
        for why, pattern in CHECKS:
            if re.search(pattern, line):
                note(num, why)
    if plain > 260:
        note(1, "检查篇幅，保留必要范围和验收，其余细节放资料链接")
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file", type=Path)
    p.add_argument("--title")
    p.add_argument("--name", action="append", default=[])
    a = p.parse_args()
    findings = review(a.file.read_text(encoding="utf-8-sig"), a.title, a.name)
    output(
        {
            "review": findings,
            "note": "0 表示标题，其他为正文行号。仍须人工检查人名、业务含义和验收。",
        }
    )
    if findings:
        raise SystemExit(2)


if __name__ == "__main__":
    run(main)
