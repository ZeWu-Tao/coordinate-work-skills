#!/usr/bin/env python3
"""Read workspace issues and build candidate lists. This script never writes to Multica."""

import argparse
import datetime as dt
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor

import access
import local
import memory
from local import CFG, cli, execute, now, output, roster, run, scrub

FIELDS = "id,workspace_id,identifier,title,status,status_name,status_category,priority,assignee_id,assignee_type,creator_id,creator_type,project_id,parent_issue_id,start_date,due_date,created_at,updated_at,blocked_count,blocked_by,duplicate_of"
ALLOWED = {
    ("workspace", "list"),
    ("workspace", "member"),
    ("project", "list"),
    ("issue", "list"),
    ("issue", "get"),
    ("issue", "search"),
    ("issue", "children"),
    ("issue", "comment"),
    ("issue", "subscriber"),
}
PRIORITIES = {
    "urgent": "紧急",
    "high": "高",
    "medium": "中",
    "low": "低",
    "none": "未设",
}
STATES = {
    "backlog": "储备",
    "todo": "待办",
    "in_progress": "进行中",
    "in_review": "待评审",
    "blocked": "受阻",
    "done": "已完成",
    "cancelled": "已取消",
    "canceled": "已取消",
}


def one(items, what):
    items = list(items)
    if len(items) != 1:
        raise ValueError(f"{what} 匹配到 {len(items)} 个候选，需核实后再操作。")
    return items[0]


def local_day(s):
    if not s:
        return None
    if len(s) == 10:
        return dt.date.fromisoformat(s).isoformat()
    return (
        dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(local.TZ).date().isoformat()
    )


def compact(s):
    return re.sub(r"[\s\W_]+", "", unicodedata.normalize("NFKC", str(s or "")).lower())


def active_refs(item, field):
    """Keep only open dependencies, including explicit resource constraints."""
    refs = []
    for ref in item.get(field) or ():
        if not isinstance(ref, dict) or not ref.get("identifier"):
            raise ValueError("关系数据不完整，请回读任务详情。")
        if not ref.get("closed") and ref.get("status") not in ("done", "cancelled", "canceled"):
            refs.append(ref["identifier"])
    return list(dict.fromkeys(refs))


def today_review(row, state, day):
    """Only used for explicitly scheduled work. This command never writes."""
    if row["closed"] or state not in ("todo", "backlog", "in_progress", "blocked"):
        return []
    if row["start"] and row["start"] > day:
        return ["开始日仍在未来，核对当天安排"]
    if state == "blocked" or row["blocked_by"] or "受阻" in row["flags"]:
        return ["存在阻塞，核对前置和恢复条件"]
    if state in ("todo", "backlog"):
        return ["已明确今天执行，状态仍为" + row["status"] + "，确认可开工后应为进行中"]
    return []


class Workspace:
    def __init__(self):
        access.multica(CFG["profile"], CFG["workspace_id"], CFG["web"], CFG)
        self.base = cli("multica", CFG["profile"])[:]
        self.binary = self.base[0]
        self.wid = CFG["workspace_id"]
        self.base += ["--workspace-id", self.wid]
        with ThreadPoolExecutor(2) as pool:
            members = pool.submit(self.read, "workspace", "member", "list", CFG["slug"])
            projects = pool.submit(self.read, "project", "list")
            self.team, self.projects = members.result(), projects.result()
        if any(m.get("workspace_id") != self.wid for m in self.team):
            raise RuntimeError("成员返回的工作区不符。")
        self.people = {m["user_id"]: m["name"] for m in self.team}
        self.labels = {p["id"]: p.get("title") or p.get("name") for p in self.projects}
        if self.people.get(CFG["user_id"]) != CFG["self"]:
            raise RuntimeError("本人不在工作区，或姓名已变化，请重新验证。")

    def read(self, *args):
        if (
            args[:2] not in ALLOWED
            or args[:2] in {("workspace", "member"), ("issue", "comment"), ("issue", "subscriber")}
            and args[2:3] != ("list",)
        ):
            raise ValueError("仅支持指定查询。")
        return execute(self.base + list(args) + ["--output", "json"])

    def member(self, name):
        if name in self.people:
            return name
        return one(
            (m["user_id"] for m in self.team if m["name"].strip() == name),
            "成员 " + name,
        )

    def project(self, title):
        return one(
            (
                p["id"]
                for p in self.projects
                if self.labels[p["id"]] == title
                and not p.get("archived_at")
                and p["workspace_id"] == self.wid
            ),
            "项目 " + title,
        )

    def resolve(self, name, title=None):
        return {
            "cli": self.binary,
            "profile": CFG["profile"],
            "workspace_id": self.wid,
            "name": name,
            "user_id": self.member(name),
            "project": title,
            "project_id": self.project(title) if title else None,
        }

    def pages(self, uid=None, descriptions=False, project=None):
        # The server caps pages at 100. Never infer completion from a short page.
        items, seen, total = [], set(), None
        for _ in range(10000):
            p = self.read(
                "issue",
                "list",
                "--sort",
                "created_at",
                "--direction",
                "desc",
                "--limit",
                "100",
                "--offset",
                str(len(items)),
                "--fields",
                FIELDS + (",description" if descriptions else ""),
                *(["--assignee-id", uid] if uid else []),
                *(["--project", project] if project else []),
            )
            if total is None:
                total = p["total"]
            data = p["issues"]
            if (
                not isinstance(data, list)
                or p["total"] != total
                or p.get("offset", len(items)) != len(items)
            ):
                raise RuntimeError("分页期间任务总数或偏移发生变化，请重新查询。")
            for i in data:
                if (
                    (project and i.get("project_id") != project)
                    or i.get("workspace_id") != self.wid
                    or i["id"] in seen
                    or (uid and i.get("assignee_id") != uid)
                ):
                    raise RuntimeError("任务重复或负责人不匹配，不能依此派单。")
                seen.add(i["id"])
            items.extend(data)
            if p.get("has_more") is False and len(items) == total:
                return items
            if p.get("has_more") is not True or not data:
                break
        raise RuntimeError("任务分页不完整，暂停相关派单。")

    def row(self, i):
        key = i["identifier"]
        state = i.get("status") or ""
        category = i.get("status_category") or state
        waiting = active_refs(i, "blocked_by")
        blocked = bool(
            waiting or state == "blocked" or (i.get("blocked_count") and not i.get("blocked_by"))
        )
        closed = state in {"done", "cancelled", "canceled"} or category in {
            "completed",
            "done",
            "cancelled",
            "canceled",
        }
        due = local_day(i.get("due_date"))
        date = now().date().isoformat()
        flags = []
        if not closed:
            if blocked:
                flags.append("受阻")
            if due and due < date:
                flags.append("已逾期")
            elif due == date:
                flags.append("今天到期")
            elif not due:
                flags.append("未定截止日")

        def actor(k):
            ident = i.get(k + "_id")
            if not ident:
                return "未指派" if k == "assignee" else "待核实"
            if i.get(k + "_type") in ("agent", "squad"):
                return "智能体或小队，待核实"
            return self.people.get(ident, "姓名待核实")

        return {
            "key": key,
            "url": CFG["web"] + "/" + CFG["slug"] + "/issues/" + key,
            "title": scrub(i["title"]),
            "owner": actor("assignee"),
            "creator": actor("creator"),
            "created": local_day(i.get("created_at")),
            "updated": i.get("updated_at"),
            "project": self.labels.get(
                i.get("project_id"), "项目待核实" if i.get("project_id") else "未归项目"
            ),
            "status": STATES.get(state, i.get("status_name") or state),
            "closed": closed,
            "priority": PRIORITIES.get(i.get("priority"), i.get("priority") or "未设"),
            "start": local_day(i.get("start_date")),
            "due": due,
            "flags": flags,
            "blocked_by": waiting,
            "has_parent": bool(i.get("parent_issue_id")),
            "duplicate": bool(i.get("duplicate_of")),
        }

    def relations(self, keys, today=False):
        """Map parents and children across projects. Verify both sides of active waits."""
        keys = list(dict.fromkeys(keys))
        if not keys or not all(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*-\d+", k) for k in keys):
            raise ValueError("任务编号应为工作区前缀和数字。")
        visible = self.pages()
        index = {i["identifier"]: i for i in visible}
        id_key = {i["id"]: i["identifier"] for i in visible}
        if any(k not in index for k in keys):
            raise ValueError(
                "以下任务当前不可见，请核实编号或权限。"
                + "、".join(k for k in keys if k not in index)
            )
        with ThreadPoolExecutor(4) as pool:
            current = list(pool.map(lambda k: self.read("issue", "get", k), keys))
        for k, item in zip(keys, current):
            if (
                item["workspace_id"] != self.wid
                or item["identifier"] != k
                or item["id"] != index[k]["id"]
            ):
                raise RuntimeError("任务身份与列表不一致。")
            index[k] = item
        children = {}
        for item in index.values():
            children.setdefault(item.get("parent_issue_id"), []).append(item["identifier"])
        rows = []
        for item in current:
            row = self.row(item)
            parent_id = item.get("parent_issue_id")
            row["parent"] = id_key.get(parent_id)
            row["children"] = sorted(children.get(item["id"], []))
            row["blocking"] = active_refs(item, "blocking")
            row["via"] = {
                r["identifier"]: r.get("via")
                for r in item.get("blocked_by") or []
                if r["identifier"] in row["blocked_by"]
            }
            notes = []
            if parent_id and not row["parent"]:
                notes.append("父任务不可见")
            if not row["closed"]:
                if not item.get("assignee_id"):
                    notes.append("未指派")
                if not item.get("project_id"):
                    notes.append("未归项目")
                if not item.get("priority") or item["priority"] == "none":
                    notes.append("优先级未设")
                if row["start"] and row["due"] and row["start"] > row["due"]:
                    notes.append("开始时间晚于截止时间")
                if item["status"] == "blocked" and not row["blocked_by"]:
                    notes.append("受阻但未见未完成的前置任务，核对外部原因或是否可恢复")
                if item.get("blocked_count") and not item.get("blocked_by"):
                    notes.append("阻塞明细缺失，需复查")
            for field, reverse in (("blocked_by", "blocking"), ("blocking", "blocked_by")):
                for target in row[field]:
                    if target not in index:
                        notes.append(target + " 不可见，关系待核对")
                    elif target in keys and row["key"] not in active_refs(index[target], reverse):
                        notes.append(target + " 反向关系待核对")
            if today:
                notes.extend(today_review(row, item["status"], now().date().isoformat()))
            row["review"] = notes
            rows.append(row)
        return {"as_of": now().isoformat(), "tasks": rows}

    def detail(self, key):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*-\d+", key):
            raise ValueError("请用完整的任务编号。")
        i = self.read("issue", "get", key)
        if i["workspace_id"] != self.wid or i["identifier"] != key:
            raise RuntimeError("任务与工作区不符。")
        comments = self.read("issue", "comment", "list", key, "--compact", "--full")
        children = self.read("issue", "children", key)
        subscribers = self.read("issue", "subscriber", "list", key)
        if any(x.get("issue_id") != i["id"] for x in subscribers):
            raise RuntimeError("订阅人与任务不匹配")
        return dict(
            self.row(i),
            description=scrub(i.get("description")),
            revision=i["revision"],
            description_revision=i["description_revision"],
            child_count=children["total"],
            subscribers=[
                {"name": self.people.get(s.get("user_id"), "待核实"), "delivery": s.get("delivery")}
                for s in subscribers
            ],
            comments=[
                {
                    "at": x.get("created_at"),
                    "author": self.people.get(x.get("author_id"), "待核实"),
                    "mentioned": [
                        self.people.get(uid, "待核实")
                        for uid in re.findall(r"mention://member/([\w-]+)", x.get("content") or "")
                    ],
                    "text": scrub(x.get("content")),
                }
                for x in comments
            ],
        )

    def check_wait(self, waiting, upstream):
        index = {i["identifier"]: i for i in self.pages()}
        if waiting not in index or upstream not in index:
            raise ValueError("目标或前置不可见")
        if self.row(index[waiting])["closed"] or self.row(index[upstream])["closed"]:
            raise ValueError("任务已结束，核对实际工作")
        if upstream in active_refs(index[waiting], "blocked_by"):
            return {"result": "已有关系，勿重复添加"}
        pending, seen = [upstream], set()
        while pending:
            key = pending.pop()
            if key == waiting:
                raise ValueError("将形成循环依赖或自阻塞")
            if key in seen:
                continue
            seen.add(key)
            item = index.get(key)
            if not item or (item.get("blocked_count") and not item.get("blocked_by")):
                raise ValueError("上游不可见或关系缺失，需补查")
            pending.extend(active_refs(item, "blocked_by"))
        return {
            "waiting": waiting,
            "upstream": upstream,
            "result": "可见路径未发现循环，仍需核实真实依赖",
        }

    def scan(self, terms, show_index):
        terms = list(dict.fromkeys(t.strip() for t in terms))
        if not all(compact(t) and not t.startswith("-") for t in terms):
            raise ValueError("需提供有意义的关键词。")
        fields = (
            local.help_text(self.base + ["issue", "list"])
            .partition("Valid fields:")[2]
            .splitlines()
        )
        has_body = bool(fields and "description" in [x.strip() for x in fields[0].split(",")])
        items = self.pages(descriptions=has_body)
        has_body = has_body and any(i.get("description") is not None for i in items)
        index = {i["identifier"]: i for i in items}
        hits = {}
        warnings = []
        for t in terms:
            a = self.read("issue", "search", t, "--limit", "100", "--include-closed")
            found = a["issues"]
            if a.get("comments_incomplete"):
                warnings.append("评论未搜索完整，请按项目补查或稍后重试 " + t)
            if len(found) >= 100 or a.get("has_more") or a.get("total", 0) > len(found):
                warnings.append("检索可能截断，请缩小检索词并核对评论：" + t)
            for item in found:
                key = item["identifier"]
                if key not in index:
                    warnings.append("检索与分页结果不一致：" + key)
                    continue
                hits.setdefault(key, set()).add(item.get("match_source") or "检索")
        normalized = [compact(t) for t in terms]
        matches = []
        for i in items:
            k = i["identifier"]
            body = i.get("description") or ""
            source = compact(i["title"] + " " + body)
            if any(t in source for t in normalized):
                hits.setdefault(k, set()).add("标题或正文")
            if k in hits:
                if not has_body and len(matches) < 12:
                    target = self.read("issue", "get", k)
                    if target.get("id") != i["id"] or target.get("workspace_id") != self.wid:
                        raise RuntimeError("查重期间任务身份变化，请重新核对")
                    body = target.get("description") or ""
                matches.append(
                    dict(self.row(i), sources=sorted(hits[k]), excerpt=scrub(body)[:280])
                )
        data = {
            "as_of": now().isoformat(),
            "checked": len(index),
            "coverage": (
                "全量标题、列表正文与服务端检索"
                if has_body
                else "全量标题及服务端正文、评论检索。另回读前 12 项候选的正文，其他相关项用 detail 逐个补查。"
            ),
            "warnings": warnings,
            "decision": "检索只找候选，仍需逐项判断业务重叠，未执行写入。",
            "candidates": matches,
        }
        if show_index:
            data["other_titles"] = [
                [k, scrub(i["title"])] for k, i in index.items() if k not in hits
            ]
        return data


def scope(who, day, exclude=()):
    choices = [who] if isinstance(who, str) else who
    members = roster(day) if {"team", "members"}.intersection(choices) else []
    aliases = {"me": [CFG["self"]], "team": [CFG["self"]] + members, "members": members}
    names = dict.fromkeys(n for key in choices for n in aliases.get(key, [key]))
    return [name for name in names if name not in exclude]


def summarize(who, ws, include_closed, day=None, exclude=(), project=None):
    day = day or now().date().isoformat()
    names = scope(who, day, exclude)
    resolved, warnings = {}, []
    for name in names:
        try:
            uid = (
                CFG["user_id"]
                if name == CFG["self"] and set(who).intersection({"me", "team"})
                else ws.member(name)
            )
        except ValueError as exc:
            warnings.append({"name": name, "reason": str(exc)})
            continue
        if uid in resolved.values():
            raise ValueError("不同姓名指向同一账号，请先核实成员身份。")
        resolved[name] = uid
    groups = []
    project_id = ws.project(project) if project else None
    if resolved:
        with ThreadPoolExecutor(min(4, len(resolved))) as pool:
            groups = list(
                pool.map(lambda uid: ws.pages(uid, project=project_id), resolved.values())
            )
    records = []
    for name, items in zip(resolved, groups):
        rows = [ws.row(item) for item in items]
        rows = [r for r in rows if include_closed or not r["closed"]]
        rows.sort(
            key=lambda i: (
                i["closed"],
                "已逾期" not in i["flags"],
                "受阻" not in i["flags"],
                i["due"] or "9999-12-31",
                list(PRIORITIES.values()).index(i["priority"])
                if i["priority"] in PRIORITIES.values()
                else 5,
            )
        )
        records.append(
            {"name": ws.people.get(resolved[name], name), "count": len(rows), "tasks": rows}
        )
    return {
        "as_of": now().isoformat(),
        "roster_date": day,
        "project_filter": project,
        "scope": names,
        "include_closed": include_closed,
        "members": records,
        "unresolved": warnings,
    }


def card_data(report):
    options = memory.values("卡片")
    grouping = options.get("分组", "按人")
    wanted = memory.SPLIT.split(options.get("字段", memory.DEFAULT["卡片"]["字段"]))
    order = options.get("排序", "风险优先")

    def sort_key(r):
        priority = list(PRIORITIES.values())
        pr = priority.index(r["priority"]) if r["priority"] in priority else 9
        due = r["due"] or "9999-12-31"
        risk = ("已逾期" not in r["flags"], "受阻" not in r["flags"])
        fields = {
            "风险优先": (risk, due, pr),
            "优先级优先": (pr, due, risk),
            "截止优先": (due, risk, pr),
        }
        label = {"按人": r["owner"], "按项目": r["project"]}.get(grouping, "")
        return (label, r["closed"], fields.get(order, fields["风险优先"]), r["key"])

    warnings = report.get("unresolved", [])
    rows = [
        {
            "label": w["name"],
            "color": "amber",
            "text": "账号待核实，未计入任务统计。",
            "meta": [w["reason"]],
        }
        for w in warnings
    ]
    ordered = []
    for group in report["members"]:
        if not group["tasks"]:
            rows.append(
                {
                    "label": group["name"],
                    "color": "gray",
                    "text": "本次范围内未查到直接指派的任务。",
                }
            )
        ordered.extend(group["tasks"])
    for r in sorted(ordered, key=sort_key):
        flags = r["flags"]
        color = (
            "gray"
            if r["closed"]
            else "red"
            if "已逾期" in flags
            else "amber"
            if "受阻" in flags or "今天到期" in flags
            else "blue"
        )
        label = (
            r["owner"]
            if grouping == "按人"
            else r["project"]
            if grouping == "按项目"
            else r["status"]
        )
        meta = [r["status"]] if grouping != "不分组" else []
        if grouping != "按人":
            meta.append("负责人 " + r["owner"])
        extras = {
            "创建人": "创建人 " + r["creator"],
            "创建日": (r["created"] or "日期待核实") + " 创建",
            "项目": r["project"] if grouping != "按项目" else "",
            "优先级": "优先级 " + r["priority"],
            "开始日": (r["start"] + " 开始") if r["start"] else "",
            "截止日": (r["due"] + " 截止") if r["due"] else "",
            "前置": ("等待 " + "、".join(r["blocked_by"]))
            if r["blocked_by"] and not r["closed"]
            else "",
        }
        meta.extend(extras[x.strip()] for x in wanted if extras.get(x.strip()))
        meta.extend(f for f in flags if f != r["status"])
        rows.append(
            {
                "label": label,
                "color": color,
                "text": {"url": r["url"], "text": r["key"] + " " + r["title"]},
                "meta": meta,
            }
        )
    count = sum(g["count"] for g in report["members"])
    label = "全部指派任务" if report["include_closed"] else "未结束任务"
    if len(report["members"]) == 1 and not warnings:
        label = report["members"][0]["name"] + " · " + label
    if report.get("project_filter"):
        label = report["project_filter"] + " · " + label
    if not rows:
        return {
            "kind": "任务",
            "title": "本次没有符合范围的成员",
            "tone": "amber",
            "rows": [
                {
                    "label": "人员范围",
                    "color": "amber",
                    "text": "没有可查询的人，未扩大到其他同事。",
                }
            ],
        }
    data = {
        "title": label + " · " + report["as_of"][:16].replace("T", " "),
        "kind": "任务",
        "badge": f"已查 {len(report['members'])} 人 · {count} 项"
        if not warnings
        else f"部分结果 · {len(warnings)} 人待核实",
        "rows": rows,
    }
    if report.get("roster_date", report["as_of"][:10]) != report["as_of"][:10]:
        data["note"] = {
            "label": "名单日期",
            "text": report["roster_date"] + "，任务状态为本次查询结果。",
        }
    return data


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("tasks")
    t.add_argument(
        "--who",
        nargs="+",
        default=["me"],
        help="me、team、members 或一到多个准确姓名，可组合",
    )
    t.add_argument("--project", help="仅查准确项目名对应的项目，适用于临时支援")
    t.add_argument("--exclude", nargs="+", default=[], help="仅本次排除的姓名")
    t.add_argument(
        "--roster-date",
        type=lambda x: dt.date.fromisoformat(x).isoformat(),
        help="仅选择指定日期的组员，任务状态仍为实时查询",
    )
    t.add_argument("--include-closed", action="store_true")
    target = t.add_mutually_exclusive_group()
    target.add_argument("--card", help="指定只读卡片文件，省略时自动生成，始终使用固定模板")
    target.add_argument("--card-dir", help="为本次会话指定卡片目录，自动生成新文件名")
    t.add_argument("--json", action="store_true", help="用于分析或筛选的原始数据，仍生成卡片和引用")
    s = sub.add_parser("scan")
    s.add_argument("terms", nargs="+")
    s.add_argument("--index", action="store_true")
    r = sub.add_parser("resolve")
    r.add_argument("name")
    r.add_argument("--project")
    sub.add_parser("detail").add_argument("key")
    rel = sub.add_parser("relations")
    rel.add_argument("keys", nargs="+")
    rel.add_argument(
        "--today", action="store_true", help="检查明确安排在今天的执行单是否漏改状态，只读"
    )
    wait = sub.add_parser("check-wait")
    wait.add_argument("waiting")
    wait.add_argument("upstream")
    sub.add_parser("projects")
    o = p.parse_args()
    w = Workspace()
    if o.cmd == "tasks":
        result = summarize(o.who, w, o.include_closed, o.roster_date, o.exclude, o.project)
        import render_card

        card = card_data(result)
        path = render_card.save(card, o.card, directory=o.card_dir)
        if not o.json:
            print(card.get("badge") or card["title"])
            render_card.show(path)
            return
        result["card"] = path
        result["visualize"] = render_card.reference(path)
    elif o.cmd == "check-wait":
        result = w.check_wait(o.waiting, o.upstream)
    elif o.cmd == "scan":
        result = w.scan(o.terms, o.index)
    elif o.cmd == "resolve":
        result = w.resolve(o.name, o.project)
    elif o.cmd == "detail":
        result = w.detail(o.key)
    elif o.cmd == "relations":
        result = w.relations(o.keys, today=o.today)
    else:
        result = [{"title": w.labels[x["id"]], "status": x.get("status")} for x in w.projects]
    output(result)


if __name__ == "__main__":
    run(main, bound=True)
