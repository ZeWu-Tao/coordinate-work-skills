"""Subscribe explicit people and request child issues in one parent comment. Preview by default."""

import argparse
import re
import uuid

from local import CFG, execute, output, run, scrub
from multica import Workspace


def handoff(w, key, watch, asks, apply=False):
    if not re.fullmatch(r"[\w-]+-\d+", key) or key.startswith("-") or not (watch or asks):
        raise ValueError("需要明确的原单和至少一个订阅或提及对象")
    targets = list(dict.fromkeys(w.member(name) for name in watch))
    responsibilities = {}
    for pair in asks:
        topic, sep, person = pair.partition("=")
        if not sep or not re.fullmatch(r"[\w /·、-]{1,30}", topic) or not topic.strip():
            raise ValueError("按 领域=已确认的负责人 提供分工")
        uid = w.member(person.strip())
        if uid == CFG["user_id"]:
            raise ValueError("本人负责的部分请按实际执行范围建子单")
        if topic.strip() in responsibilities and responsibilities[topic.strip()] != uid:
            raise ValueError("同一领域有多名负责人，请先分清职责")
        responsibilities[topic.strip()] = uid
    for uid in set(targets).union(responsibilities.values()):
        if (
            not re.fullmatch(r"[\w-]+", uid)
            or any(c in w.people[uid] for c in "[]@\\\n\r")
            or scrub(w.people[uid]) != w.people[uid]
        ):
            raise ValueError("人员显示名或标识需核对")
    lines = {}
    for topic, uid in sorted(responsibilities.items()):
        lines.setdefault(uid, []).append(topic)
    note = "\n".join(
        f"[@{w.people[u]}](mention://member/{u}) 请在这张任务下创建{'、'.join(t)}子任务，写清交付内容，指定实际执行人并选好项目。"
        for u, t in lines.items()
    )

    def current():
        v = w.read("issue", "get", key)
        if v["identifier"] != key or v["workspace_id"] != w.wid:
            raise ValueError("工作区或原单不符")
        return v

    item = current()
    if note and (item.get("assignee_id") != CFG["user_id"] or w.row(item)["closed"]):
        raise ValueError("请确认这是本人主责并仍开放的父任务，其他情况需单独核实")

    def following():
        rows = w.read("issue", "subscriber", "list", key)
        if any(x.get("issue_id") != item["id"] for x in rows):
            raise ValueError("订阅数据与任务不符")
        return {
            x["user_id"]
            for x in rows
            if x.get("user_type") == "member" and x.get("delivery") in ("all", "key_updates")
        }

    def comment_state():
        if not note:
            return "不发送"
        comments = w.read("issue", "comment", "list", key, "--full")
        if any(x.get("issue_id") != item["id"] for x in comments):
            raise ValueError("评论与任务不符")
        matches = [
            x
            for x in comments
            if x.get("author_id") == CFG["user_id"] and (x.get("content") or "").strip() == note
        ]
        if matches:
            return "已存在"
        for x in comments:
            body = x.get("content") or ""
            if "子任务" in body and any("mention://member/" + u in body for u in lines):
                return "可能已通知，请核对原评论"
        return "待发送"

    before = following()
    needs = [u for u in targets if u not in before]
    state = comment_state()
    report = dict(
        单号=key,
        标题=scrub(item["title"]),
        待加订阅=[w.people[u] for u in needs],
        拆单提醒=scrub(note),
        评论=state,
    )
    if not apply:
        return dict(report, 模式="预览，未写入")
    if state.startswith("可能"):
        raise ValueError(state)

    def confirm():
        latest = current()
        for k in (
            "id",
            "assignee_id",
            "project_id",
            "title",
            "status",
            "parent_issue_id",
            "description_revision",
        ):
            if item.get(k) != latest.get(k):
                raise RuntimeError("原单已有新变化，请核对已完成的分步操作")

    def once(args, verified):
        try:
            execute(w.base + args + ["--output", "json"])
        except RuntimeError:
            pass
        if not verified():
            raise RuntimeError("未能确认本次写入，先查原单和已完成步骤，不要直接重试")

    added = []
    for uid in needs:
        confirm()
        if uid not in following():
            once(
                ["issue", "subscriber", "add", key, "--user-id", uid],
                lambda member=uid: member in following(),
            )
            added.append(w.people[uid])
    if state == "待发送":
        confirm()
        if comment_state() != "待发送":
            raise RuntimeError("评论有变化，请核对原单和已加订阅")
        key_id = str(
            uuid.uuid5(uuid.NAMESPACE_URL, "|".join((w.wid, item["id"], CFG["user_id"], note)))
        )
        once(
            ["issue", "comment", "add", key, "--content", note, "--idempotency-key", key_id],
            lambda: comment_state() == "已存在",
        )
        state = "已回读"
    if not before.union(targets).issubset(following()):
        raise RuntimeError("订阅清单发生变化，请重新核对")
    confirm()
    return dict(
        单号=key,
        新增订阅=added,
        订阅已核实=[w.people[u] for u in targets],
        提及=[w.people[u] for u in lines],
        评论=state,
        已代建子单=False,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("key")
    p.add_argument("--watch", action="append", default=[], help="订阅人，可重复")
    p.add_argument("--ask", action="append", default=[], help="领域=已确认的拆单负责人，可重复")
    p.add_argument("--apply", action="store_true", help="已得到本次明确指令后实际执行")
    a = p.parse_args()
    output(handoff(Workspace(), a.key, a.watch, a.ask, a.apply))


if __name__ == "__main__":
    run(main, bound=True)
