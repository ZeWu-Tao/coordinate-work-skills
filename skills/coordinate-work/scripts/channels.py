#!/usr/bin/env python3
"""Read a named DingTalk group or a specific Feishu table. No sends, edits or uploads."""

import argparse
import datetime as dt
import json
import re
from urllib.parse import parse_qs, urlsplit

import access
import local
from local import CFG, cli, execute, now, output, run, scrub


def ding(*args):
    return execute(cli("dws", CFG["ding_profile"]) + [*args, "--format", "json"])


def fei(*args):
    return execute(
        cli("lark-cli", CFG["feishu_profile"]) + [*args, "--as", "user", "--format", "json"]
    ).get("data", {})


def ding_identity():
    r = access.ding(CFG["ding_profile"], CFG)
    return {"user": r["ding_user"], "corp": r["organization"]}


def fei_identity():
    r, scopes = access.feishu(CFG["feishu_profile"], CFG)
    return {
        "user": r["feishu_user"],
        "read_scopes": sorted(s for s in scopes if s.endswith((":read", ":readonly", ":retrieve"))),
    }


def instant(s, default):
    if not s:
        return default
    t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    return (
        t.astimezone(local.TZ)
        if t.tzinfo
        else (t.replace(tzinfo=local.TZ) if local.TZ else t.astimezone())
    )


def chat_text(value):
    # Some team messages put a login and an unlabelled password below a URL.
    text = str(value or "").replace("\r\n", "\n")
    text = re.sub(
        r"(?im)^https?://\S+[ \t]*\n[ \t]*[a-z0-9_.@-]{1,80}[ \t]*\n"
        r"[ \t]*(?=[!-~]*[0-9!@#$%^&*+_=])[!-~]{6,128}[ \t]*$",
        "[登录信息已隐藏]",
        text,
    )
    return scrub(text)


def read_group(name, start, end, limit, keep_ids, private=False):
    ding_identity()
    if start >= end or not name.strip() or name.startswith("-") or not 1 <= limit <= 10000:
        raise ValueError("检查群名、起止时间和 1–10000 的消息上限。")
    if private:
        target = ["--open-dingtalk-id", name]
    else:
        q = ding(
            "chat",
            "+chat-search",
            "--query",
            name,
            "--page-size",
            "50",
            "--page-all",
            "--page-limit",
            "10",
        )
        choices = q["chats"]
        found = [g for g in choices if (g.get("name") or g.get("title")) == name]
        if (
            len(found) != 1
            or q.get("complete") is not True
            or q.get("hasMore")
            or q.get("failedCount")
        ):
            sample = [
                {"name": g.get("name") or g.get("title"), "members": g.get("memberCount")}
                for g in choices[:6]
            ]
            raise ValueError(
                "群名没有唯一匹配，或结果不完整。未读消息。候选 "
                + json.dumps(sample, ensure_ascii=False)
            )
        group = found[0]
        target = ["--group", group["openConversationId"]]
    v = ding(
        "chat",
        "+chat-messages",
        *target,
        "--start",
        start.isoformat(timespec="seconds"),
        "--end",
        end.isoformat(timespec="seconds"),
        "--order",
        "desc",
        "--limit",
        "40",
        "--page-all",
        "--page-limit",
        str(min(350, limit // 30 + 3)),
        "--max-items",
        str(limit),
        "--no-reactions",
        "--with-threads",
    )
    msgs = []
    for m in v["messages"]:
        qmsg = m.get("quotedMessage") or {}
        quote = qmsg.get("text", "") if isinstance(qmsg, dict) else str(qmsg)
        line = {
            "at": m.get("createTime"),
            "sender": scrub(m.get("sender")),
            "type": m.get("messageType"),
            "text": chat_text(m.get("text")),
            "quote": chat_text(quote),
            "attachments": len(m.get("resourceRefs") or []),
        }
        if keep_ids:
            line["message_id"] = m.get("messageId")
        msgs.append(line)
    enrichment = v.get("enrichment") or {}
    whole = (
        v.get("complete") is True
        and not any(
            v.get(f)
            for f in (
                "hasMore",
                "failedCount",
                "partial",
                "decryptFailedCount",
                "truncated",
                "truncatedByPageLimit",
                "truncatedByResultLimit",
            )
        )
        and v.get("count", len(msgs)) == len(msgs)
    )
    return {
        "conversation": "指定私聊" if private else name,
        "start": start.isoformat(),
        "end_exclusive": end.isoformat(),
        "message_page_complete": whole,
        "thread_details_complete": enrichment.get("complete"),
        "decrypt_failures": v.get("decryptFailedCount", 0),
        "reply_count": enrichment.get("threadReplyCount"),
        "stop": v.get("stopReason"),
        "count": len(msgs),
        "messages": sorted(msgs, key=lambda m: m.get("at") or ""),
    }


def short_value(c):
    if isinstance(c, list):
        return [short_value(x) for x in c]
    if isinstance(c, dict):
        # Scoped to visible link/person/association fields. Exclude raw tokens and signed downloads.
        return {
            k: short_value(v)
            for k, v in c.items()
            if k in ("name", "text", "link", "url", "id", "title", "value")
        }
    return scrub(c) if isinstance(c, str) else c


def read_base(url, table, view, all_views, fields):
    fei_identity()
    u = urlsplit(url)
    if (
        u.scheme != "https"
        or not (u.hostname or "").endswith((".feishu.cn", ".larksuite.com"))
        or u.username
        or u.password
    ):
        raise ValueError("需要已核实的飞书多维表格链接。")
    m = re.fullmatch(r"/(base|wiki)/([a-zA-Z0-9_-]+)/?", u.path)
    if not m:
        raise ValueError("只支持 /base/ 或 /wiki/ 表格链接。")
    token = m[2]
    if m[1] == "wiki":
        node = fei("wiki", "spaces", "get_node", "--token", token)["node"]
        if str(node.get("obj_type", "")).lower() not in ("bitable", "base"):
            raise ValueError("此知识库页面不是多维表格，请按实际文档类型读取。")
        token = node["obj_token"]
    info = fei("base", "+base-get", "--base-token", token)["base"]
    tabs = []
    flags = local.help_text(cli("lark-cli", CFG["feishu_profile"]) + ["base", "+table-list"])
    paged = "--offset" in flags and "--limit" in flags
    for _ in range(50):
        loaded = fei(
            "base",
            "+table-list",
            "--base-token",
            token,
            *(["--offset", str(len(tabs)), "--limit", "100"] if paged else []),
        )
        if isinstance(loaded, list):
            loaded = {"tables": loaded}
        tabs.extend(loaded["tables"])
        if len({x["id"] for x in tabs}) != len(tabs):
            raise RuntimeError("表目录有重复行，请重读")
        if len(tabs) == loaded.get("total", -1 if paged else len(tabs)) and not loaded.get(
            "has_more"
        ):
            break
        if not loaded["tables"] or not paged:
            raise RuntimeError("表目录不完整。")
    else:
        raise RuntimeError("表目录超过分页上限。")
    result = {
        "name": scrub(info.get("name")),
        "tables": [{"id": a["id"], "name": scrub(a["name"])} for a in tabs],
    }
    query = parse_qs(u.query)
    qtable = query.get("table", [""])[0]
    table = table or qtable
    if not table:
        return result
    if not any(a["id"] == table for a in tabs):
        raise ValueError("未在当前文件找到目标数据表。")
    if not view and not all_views and (qtable == table or not qtable):
        view = query.get("view", [""])[0]
    args = ["--base-token", token, "--table-id", table]
    if view:
        args += ["--view-id", view]
    for field in fields:
        args.extend(["--field-id", field])
    data, seen = [], set()
    schema, rev = None, None
    for _ in range(100):
        page = fei("base", "+record-list", *args, "--offset", str(len(data)), "--limit", "150")
        if schema is None:
            schema, rev = page["fields"], page.get("rev")
        if page["fields"] != schema or rev != page.get("rev"):
            raise RuntimeError("表格在读取中有变更，请重新核实当前视图。")
        rows = page["data"]
        if len(rows) != len(page["record_id_list"]):
            raise RuntimeError("记录 ID 与内容无法对齐。")
        for rid, values in zip(page["record_id_list"], rows):
            if rid in seen or len(values) != len(schema):
                raise RuntimeError("发现重复行或列错位。")
            data.append({"id": rid, "values": short_value(values)})
            seen.add(rid)
        if page.get("has_more") is False:
            result.update(
                table=table,
                view=view or "整张数据表",
                fields=schema,
                record_count=len(data),
                rows=data,
            )
            return result
        if not rows:
            break
    raise RuntimeError("飞书记录分页不完整。")


def confirm_owner(doc_type, doc_token):
    fei_identity()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", doc_token) or not re.fullmatch(r"[a-z0-9_]+", doc_type):
        raise ValueError("请使用返回的文件类型和实际文件标识。")
    request = {"request_docs": [{"doc_token": doc_token, "doc_type": doc_type}]}
    data = fei(
        "drive",
        "metas",
        "batch_query",
        "--user-id-type",
        "open_id",
        "--data",
        json.dumps(request, separators=(",", ":")),
    )
    rows = [
        x
        for x in data.get("metas", [])
        if x.get("doc_token") == doc_token and x.get("doc_type") == doc_type
    ]
    if len(rows) != 1 or not rows[0].get("owner_id"):
        raise RuntimeError("文件所有者尚未核实，请检查文档标识和元数据读取权限。")
    mine = rows[0]["owner_id"] == CFG["feishu_open_id"]
    return {
        "本人所有": mine,
        "核验": "所有者为当前员工" if mine else "所有者与当前员工不同，未执行转移",
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="mode", required=True)
    sub.add_parser("status").add_argument("service", choices=["ding", "feishu"])
    g = sub.add_parser("group")
    g.add_argument("name", help="精确群名，--private 时用已核实的 openDingTalkId")
    g.add_argument("--private", action="store_true", help="仅读取已核实的单聊")
    g.add_argument("--start", help="ISO 日期时间，默认今天零点")
    g.add_argument("--end", help="不含结束时刻，默认现在")
    g.add_argument("--limit", type=int, default=150)
    g.add_argument("--ids", action="store_true", help="需要附件或补查回复时才在内部使用消息 ID")
    owner = sub.add_parser("owner")
    owner.add_argument("doc_type", help="如 docx、sheet、bitable、file")
    owner.add_argument("doc_token", help="实际文档标识")
    b = sub.add_parser("base")
    b.add_argument("url")
    b.add_argument("--table")
    v = b.add_mutually_exclusive_group()
    v.add_argument("--view")
    v.add_argument("--whole-table", action="store_true", help="忽略链接中的视图筛选")
    b.add_argument("--field", action="append", default=[])
    o = ap.parse_args()
    if o.mode == "status":
        output(ding_identity() if o.service == "ding" else fei_identity())
    elif o.mode == "owner":
        output(confirm_owner(o.doc_type, o.doc_token))
    elif o.mode == "group":
        t = now()
        output(
            read_group(
                o.name,
                instant(o.start, t.replace(hour=0, minute=0, second=0)),
                instant(o.end, t),
                o.limit,
                o.ids,
                o.private,
            )
        )
    else:
        output(read_base(o.url, o.table, o.view, o.whole_table, o.field))


if __name__ == "__main__":
    run(main, bound=True)
