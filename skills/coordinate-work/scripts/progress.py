"""Preview or append one dated work update to one verified Multica issue."""

import argparse
import datetime as dt
import re
import sys
import uuid
from pathlib import Path

import local
from local import CFG, execute, output, run, scrub
from multica import Workspace

OFFSETS = {"今天": 0, "今日": 0, "昨天": 1, "昨日": 1, "前天": 2}


def work_date(day):
    today = local.now().date()
    if day in OFFSETS:
        return today - dt.timedelta(days=OFFSETS[day])
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError("请指定实际工作日，支持今天、昨天、前天或 YYYY-MM-DD。")
    date = dt.date.fromisoformat(day)
    if date > today:
        raise ValueError("未来计划不能作为已经发生的工作进展。")
    return date


def format_note(day, note, clock=None):
    date = work_date(day).isoformat()
    note = note.replace("\r\n", "\n").strip()
    if not note or re.match(r"^\d{4}[-./年]\d{1,2}[-./月]\d{1,2}", note):
        raise ValueError("请只传进展内容，实际工作日期由脚本单独放在首行。")
    if scrub(note) != note or re.search(
        r"(?i)mention://|(?:[?&](?:sign|token|code|ticket|auth)=)|\bmul_[\w-]{12,}", note
    ):
        raise ValueError("请移除敏感信息和临时链接。明确要求提及时用 --mention 传已核实的姓名。")
    if clock is not None and not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", clock):
        raise ValueError("已知具体时间才填写 HH:MM。")
    return date + (" " + clock if clock else "") + "\n" + note


def record(w, key, content, *, apply=False, mentions=()):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*-\d+", key):
        raise ValueError("先核实任务，使用完整编号。")

    def current():
        item = w.read("issue", "get", key)
        if item["identifier"] != key or item["workspace_id"] != w.wid or not item.get("id"):
            raise ValueError("任务编号或工作区不匹配，未操作。")
        if "description" not in item and "description_revision" not in item:
            raise RuntimeError("缺少正文及版本信息，无法核对原单。")
        return item

    before = current()
    people = []
    for uid in dict.fromkeys(w.member(n) for n in mentions):
        name = w.people[uid]
        if not re.fullmatch(r"[\w-]+", uid) or any(c in name for c in "[]@\\\r\n"):
            raise ValueError("请核实要提及的同事。")
        people.append(f"[@{name}](mention://member/{uid})")
    if people:
        content += "\n" + " ".join(people)
    if len(content) > 65536:
        raise ValueError("评论过长，请保留实际结果和必要资料链接。")

    def find_comment():
        items = w.read("issue", "comment", "list", key, "--full")
        if not isinstance(items, list) or any(c.get("issue_id") != before["id"] for c in items):
            raise RuntimeError("任务评论读取不完整或归属不符。")
        for c in items:
            if (
                c.get("author_id") == CFG["user_id"]
                and (c.get("content") or "").replace("\r\n", "\n").strip() == content
            ):
                return c
        return None

    row = w.row(before)
    result = {
        "任务": key,
        "标题": row["title"],
        "负责人": row["owner"],
        "项目": row["project"],
        "链接": row["url"],
        "工作日期": content.splitlines()[0],
        "评论": scrub(content),
    }
    found = find_comment()
    if not apply:
        return dict(result, 结果="已存在，未重复发布" if found else "预览，未写入")
    existing = found is not None
    stable = (
        "id",
        "title",
        "description",
        "description_revision",
        "assignee_id",
        "project_id",
        "parent_issue_id",
    )
    if not existing:
        latest = current()
        if any(before.get(k) != latest.get(k) for k in stable):
            raise RuntimeError("原单已变化，先重新核对任务和进展，尚未发评论。")
        identity = "|".join((w.wid, before["id"], CFG["user_id"], content))
        nonce = str(uuid.uuid5(uuid.NAMESPACE_URL, identity))
        # The only mutation is comment add. A timeout never triggers a second write.
        try:
            execute(
                w.base
                + [
                    "issue",
                    "comment",
                    "add",
                    key,
                    "--content-stdin",
                    "--idempotency-key",
                    nonce,
                    "--output",
                    "json",
                ],
                input_text=content,
            )
        except RuntimeError:
            pass
        try:
            found = find_comment()
        except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
            raise RuntimeError("评论写入结果待核对，请回查原单，切勿直接重发或改写正文。") from exc
    try:
        after = current()
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError("无法回读原任务，请先核实评论与正文，切勿重复发布。") from exc
    if any(before.get(k) != after.get(k) for k in ("id", "description", "description_revision")):
        raise RuntimeError(
            "核验期间任务或正文版本有变化。请核对评论和修改记录，不要重发或自动覆盖。"
        )
    if found is None:
        raise RuntimeError("未查到本人发布的对应评论，结果待核实。禁止直接重发或改写正文。")
    return dict(
        result,
        结果="已存在，未重复发布" if existing else "已追加并核验",
        评论编号=found.get("id"),
        正文未变=True,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("key", help="已核实的任务编号")
    p.add_argument("--day", required=True, help="实际工作日，今天、昨天、前天或 YYYY-MM-DD")
    p.add_argument("--time", help="有依据的工作时间 HH:MM，可省略")
    p.add_argument("--file", default="-", help="仅含进展文字的 UTF-8 文件，默认读取标准输入")
    p.add_argument("--mention", action="append", default=[], help="仅用于明确授权的提及，可重复")
    p.add_argument("--apply", action="store_true", help="确认有更新意图且目标明确后，追加一条评论")
    args = p.parse_args()
    note = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8-sig")
    content = format_note(args.day, note, args.time)
    output(record(Workspace(), args.key, content, apply=args.apply, mentions=args.mention))


if __name__ == "__main__":
    run(main, bound=True)
