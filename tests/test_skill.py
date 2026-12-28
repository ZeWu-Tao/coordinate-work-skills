import contextlib
import datetime as dt
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[1]
S = BASE / "skills" / "coordinate-work"
sys.path.insert(0, str(S / "scripts"))
import access
import bootstrap
import channels
import feishu_auth
import handoff
import local
import memory as m
import multica as mu
import progress
import render_card
import review_body

VALID = {
    "身份": {
        "层级": "兼任",
        "方向": "研发、产品",
        "岗位": "产品负责人",
        "范围": "新零售",
        "时区": "+08:00",
    },
    "群聊": {"甲群": "仅限项目"},
    "成员": {"安": "长期", "林": "2027-01-01~2027-01-31"},
    "产品": {"验收": "原型"},
    "研发": {"模块": "接口"},
}


def mock_args():
    return SimpleNamespace(
        multica_profile="corp",
        workspace="lab",
        app_url="https://work.example.org",
        ding_profile="org:1",
        feishu_profile="pro",
        document=None,
    )


def make_item(n, assign="u1", project="p1", state="todo", blocked_by=(), blocking=(), parent=None):
    return dict(
        id="i" + str(n),
        workspace_id="w",
        identifier="LAB-" + str(n),
        title="导出" + str(n),
        description="支持筛选",
        status=state,
        priority="medium",
        assignee_id=assign,
        creator_id="u1",
        project_id=project,
        start_date=None,
        due_date=None,
        blocked_by=[dict(identifier="LAB-" + str(t), status="in_progress") for t in blocked_by],
        blocking=[dict(identifier="LAB-" + str(t), status="in_progress") for t in blocking],
        created_at="2026-12-20T18:34:00Z",
        updated_at=None,
        revision=1,
        description_revision=1,
        parent_issue_id=parent,
    )


class Fake:
    def __init__(self):
        self.me = "u1"
        self.issues = [
            make_item(1, blocking=(2,)),
            make_item(2, "u2", state="blocked", blocked_by=(1,), blocking=(3,), parent="i1"),
            make_item(3, "u3", "p2", blocked_by=(2,)),
            make_item(4, "u3", "p1", "done"),
        ]
        self.names = {"u1": "周", "u2": "安", "u3": "林", "u4": "夏", "u5": "夏"}
        self.calls = []
        self.subscribers = []
        self.comments = []
        self.truncate = False
        self.writes = []
        self.bad_org = False
        self.change = False
        self.timeout = False
        self.dupe = False
        self.modern = False

    def call(self, cmd, **kw):
        self.calls.append(cmd)
        tool, *args = cmd

        def v(flag, default=None):
            return args[args.index(flag) + 1] if flag in args else default

        if "--profile" in args:
            args = args[2:]
        if "--workspace-id" in args:
            assert v("--workspace-id") == "w"
            args = args[2:]
        text = " ".join(args)
        if "--help" in args:
            if tool == "multica":
                helptext = "Valid fields: id, title, " + (
                    "status" if self.modern else "description, status"
                )
            else:
                helptext = "base +table-list" + ("" if self.modern else " --offset --limit")
            return SimpleNamespace(returncode=0, stdout=helptext, stderr="")

        def result(d):
            return SimpleNamespace(
                returncode=0, stdout=json.dumps(d, ensure_ascii=False), stderr=""
            )

        if tool == "dws":
            if text.startswith("auth status"):
                return result(
                    dict(
                        authenticated=True,
                        user_name="周同学",
                        user_id="1",
                        corp_name="另一个" if self.bad_org else "公司",
                        corp_id="org",
                    )
                )
            if text.startswith("chat +chat-list"):
                return result({"count": 0})
            if text.startswith("chat +chat-search"):
                return result(
                    {
                        "chats": [dict(name="甲群", openConversationId="g")]
                        * (2 if self.dupe else 1),
                        "complete": True,
                    }
                )
            if text.startswith("chat +chat-messages"):
                assert v("--group") == "g" or v("--open-dingtalk-id") == "account"
                return result(
                    {
                        "complete": True,
                        "messages": [
                            {"sender": "周", "text": "密码=foobar", "createTime": "09:01"}
                        ],
                    }
                )
        if tool == "lark-cli":
            if text.startswith("auth status"):
                return result(
                    dict(
                        appId="cli_public",
                        identities={
                            "user": dict(
                                openId="fe1", verified=True, userName="周工", scope="base:app:read"
                            )
                        },
                    )
                )
            if text.startswith("auth scopes"):
                return result(
                    {
                        "appId": "cli_public",
                        "userScopes": [
                            "docx:document:readonly",
                            "base:app:read",
                            "base:record:create",
                            "mail:all:read",
                        ],
                    }
                )
            if text.startswith("drive +search"):
                return result({"data": {}})
            if text.startswith("base +base-get"):
                return result({"data": {"base": {"name": "范围"}}})
            if text.startswith("base +table-list"):
                return result({"data": {"tables": [{"name": "整理", "id": "t"}], "total": 1}})
            if text.startswith("base +record-list"):
                return result(
                    {
                        "data": {
                            "fields": ["范围"],
                            "record_id_list": ["r1"],
                            "data": [["接口"]],
                            "has_more": False,
                        }
                    }
                )
        if tool == "multica":
            if text.startswith("auth status"):
                return SimpleNamespace(
                    returncode=0,
                    stdout="",
                    stderr="Server: https://api.example.org (v12)\nUser: 周\nToken: NEVERREVEAL",
                )
            if text.startswith("user profile"):
                return result(dict(id=self.me, name="周", secret="NEVERREVEAL"))
            if text.startswith("workspace list"):
                return result([dict(name="工作区", slug="lab", id="w")])
            if text.startswith("workspace member list"):
                return result(
                    [dict(user_id=k, name=x, workspace_id="w") for k, x in self.names.items()]
                )
            if text.startswith("project list"):
                return result(
                    [
                        dict(id="p1", title="订单", workspace_id="w"),
                        dict(id="p2", title="支付", workspace_id="w"),
                    ]
                )
            if text.startswith("issue list"):
                if self.modern:
                    assert "description" not in v("--fields")
                offset = int(v("--offset"))
                source = [
                    i
                    for i in self.issues
                    if (not v("--assignee-id") or v("--assignee-id") == i["assignee_id"])
                    and (not v("--project") or v("--project") == i["project_id"])
                ]
                rows = source[offset : offset + 2]
                return result(
                    dict(
                        total=len(source) + (1 if self.change and offset > 0 else 0),
                        issues=rows,
                        offset=offset,
                        has_more=False if self.truncate else offset + len(rows) < len(source),
                    )
                )
            if text.startswith("issue get"):
                return result(next(i for i in self.issues if i["identifier"] == args[2]))
            if text.startswith("issue search"):
                return result(
                    dict(issues=[self.issues[-1]], total=1, comments_incomplete=self.modern)
                )
            if text.startswith("issue children"):
                return result({"total": 1})
            if text.startswith("issue subscriber list"):
                return result(self.subscribers)
            if text.startswith("issue comment list"):
                return result(
                    [c for c in self.comments if c["issue_id"] == "i" + args[3].split("-")[-1]]
                )
            if text.startswith("issue subscriber add"):
                self.writes.append(("watch", v("--user-id")))
                self.subscribers.append(
                    dict(user_id=v("--user-id"), user_type="member", issue_id="i1", delivery="all")
                )
                return result({"ok": True})
            if text.startswith("issue comment add"):
                self.writes.append(("comment", v("--idempotency-key")))
                self.comments.append(
                    dict(
                        id="note-" + str(len(self.comments) + 1),
                        author_id="u1",
                        content=kw.get("input") if "--content-stdin" in args else v("--content"),
                        issue_id="i" + args[3].split("-")[-1],
                    )
                )
                if self.timeout:
                    raise subprocess.TimeoutExpired("cmd", 30)
                return result({"ok": True})
        raise AssertionError(cmd)


def release_metadata(tool):
    version = "1.2.3"
    tag = "v" + version
    prefix = {"multica": "multica-cli-" + version, "lark-cli": "lark-cli-" + version, "dws": "dws"}[
        tool
    ]
    assets = []
    for system in ("darwin", "linux", "windows"):
        for machine in ("arm64", "amd64"):
            filename = f"{prefix}-{system}-{machine}" + (
                ".zip" if system == "windows" else ".tar.gz"
            )
            assets.append(
                {
                    "name": filename,
                    "browser_download_url": f"https://github.com/{bootstrap.REPOS[tool]}/releases/download/{tag}/{filename}",
                    "digest": "sha256:" + "0" * 64,
                    "size": 2048,
                }
            )
    return {"tag_name": tag, "assets": assets}


class Tests(unittest.TestCase):
    def setUp(self):
        self.previous = Path.cwd()
        self.fs = tempfile.TemporaryDirectory()
        self.root = Path(self.fs.name).resolve()
        os.chdir(self.root)
        self.app_mock = patch.object(
            feishu_auth, "credentials", return_value=("cli_public", "fake-secret-unittest-only")
        )
        self.app_mock.start()
        self.fake = Fake()
        self.p1 = patch("local.find", side_effect=lambda x: x)
        self.p1.start()
        local.cli.cache_clear()
        self.p2 = patch("local.subprocess.run", side_effect=self.fake.call)
        self.p2.start()
        self.out = io.StringIO()
        with contextlib.redirect_stdout(self.out):
            self.binding = access.check(mock_args())

    def tearDown(self):
        os.chdir(self.previous)
        self.app_mock.stop()
        self.p2.stop()
        self.p1.stop()
        local.cli.cache_clear()
        self.fs.cleanup()

    def init(self, values=None):
        m.apply("init", values or VALID, self.binding)
        local.load()

    def test_access_private(self):
        self.init()
        self.assertNotIn("NEVERREVEAL", self.out.getvalue() + m.file("账号").read_text())
        self.assertEqual(m.binding()["web"], "https://work.example.org")
        if os.name != "nt":
            self.assertEqual(m.file("账号").stat().st_mode & 0o777, 0o600)

    def test_access_gaps(self):
        self.assertEqual(
            access.plan("pro", {"base:app:read"}, True)["可合并申请"],
            ["base:record:create", "docx:document:readonly"],
        )

    def test_access_changed(self):
        self.init()
        self.fake.me = "u6"
        with self.assertRaises(RuntimeError):
            mu.Workspace()
        self.fake.bad_org = True
        with self.assertRaises(RuntimeError):
            channels.ding_identity()

    def test_init_reuse(self):
        ag = Path("AGENTS.md")
        ag.write_bytes("# 原项目\r\n\r\n勿动☀\r\n".encode())
        self.init()
        before = ag.read_bytes()
        self.assertTrue(before.startswith("# 原项目\r\n\r\n勿动☀\r\n".encode()))
        with self.assertRaises(ValueError):
            m.apply("init", VALID, self.binding)
        m.apply("sync", {})
        self.assertEqual(ag.read_bytes(), before)

    def test_role_change(self):
        self.init()
        m.apply(
            "update",
            {
                "身份": {"层级": "执行", "方向": "测试", "岗位": "测试工程师"},
                "群聊": {"甲群": None},
                "私聊": {"测试主管": "仅私聊"},
            },
        )
        self.assertEqual(m.values("群聊"), {})
        ag = Path("AGENTS.md").read_text()
        self.assertNotIn("成员.md", ag)
        self.assertIn("测试.md", ag)
        self.assertTrue(m.file("产品").exists())
        self.assertRaises(ValueError, m.roster, None)

    def test_multi_intervals(self):
        self.init()
        self.assertEqual(m.roster("2027-01-01"), ["安", "林"])
        self.assertEqual(m.roster("2027-01-31"), ["安", "林"])
        self.assertEqual(m.roster("2027-02-01"), ["安"])
        with self.assertRaises(ValueError):
            m.apply("update", {"成员": {"安": "2020-01-01~2035-12-31、2036-02-10~2036-02-01"}})
        self.assertEqual(m.values("成员")["安"], "长期")

    def test_self_in_members(self):
        self.init()
        for name in ["周", "u1"]:
            with self.assertRaises(ValueError):
                m.apply("update", {"成员": {name: "长期"}})

    def test_no_overwrite_bad_input(self):
        self.init()
        with self.assertRaises(ValueError):
            m.apply("update", {"群聊": {"新群": "密码=hello"}})
        with self.assertRaises(ValueError):
            m.apply("update", {"身份": {"岗位": "产品总监"}, "卡片": {"密度": "新值"}})
        self.assertEqual(m.values("身份")["岗位"], "产品负责人")
        other = {**self.binding, "user_id": "u9"}
        with self.assertRaises(ValueError):
            m.apply("sync", {}, other)

    @unittest.skipIf(os.name == "nt", "Requires permission to create symlinks")
    def test_link_protection(self):
        self.init()
        actual = self.root / "other"
        actual.write_text("dont touch")
        m.file("群聊").unlink()
        m.file("群聊").symlink_to(actual)
        self.assertRaises(ValueError, m.apply, "update", {"群聊": {"aaa": "xxx"}})
        self.assertEqual(actual.read_text(), "dont touch")

    def test_personal(self):
        self.init({"身份": {"层级": "执行", "岗位": "业务支持", "方向": "其他"}})
        w = mu.Workspace()
        r = mu.summarize(["me"], w, False)
        self.assertEqual(
            r["members"][0]["tasks"][0]["url"], "https://work.example.org/lab/issues/LAB-1"
        )
        self.assertEqual(len(r["members"]), 1)
        self.assertRaises(ValueError, mu.summarize, ["team"], w, False)

    def test_project_filter(self):
        self.init()
        r = mu.summarize(["林"], mu.Workspace(), True, project="订单")
        self.assertEqual([x["key"] for x in r["members"][0]["tasks"]], ["LAB-4"])

    def test_repeated_person(self):
        self.init()
        r = mu.summarize(["夏"], mu.Workspace(), False)
        self.assertTrue(r["unresolved"])
        self.assertEqual(r["members"], [])

    def test_project_select(self):
        self.init()
        self.assertEqual(mu.Workspace().resolve("林", "支付")["project_id"], "p2")

    def test_scan_closed_and_page(self):
        self.init()
        r = mu.Workspace().scan(["导出"], True)
        self.assertEqual(r["checked"], 4)
        self.assertTrue(r["candidates"][-1]["closed"])
        self.assertEqual(r["candidates"][0]["created"], "2026-12-21")
        self.assertEqual(self.fake.writes, [])

    def test_modern_search(self):
        self.init()
        self.fake.modern = True
        r = mu.Workspace().scan(["筛选"], True)
        self.assertIn("评论未搜索完整", r["warnings"][0])
        self.assertTrue(
            any(x[0] == "multica" and "get" in x and "LAB-4" in x for x in self.fake.calls)
        )

    def test_modern_table(self):
        self.init()
        self.fake.modern = True
        r = channels.read_base("https://sample.feishu.cn/base/b?table=t", None, None, False, [])
        self.assertEqual(r["table"], "t")
        for call in self.fake.calls:
            if "+table-list" in call:
                self.assertNotIn("--offset", call)

    def test_paging_fail(self):
        self.init()
        self.fake.truncate = True
        self.assertRaises(RuntimeError, mu.Workspace().pages)
        self.fake.truncate = False
        self.fake.change = True
        self.assertRaises(RuntimeError, mu.Workspace().pages)

    def test_waiting(self):
        self.init()
        w = mu.Workspace()
        self.assertRaises(ValueError, w.check_wait, "LAB-1", "LAB-3")
        self.assertRaises(ValueError, w.check_wait, "LAB-1", "LAB-1")
        self.assertIn("已有", w.check_wait("LAB-2", "LAB-1")["result"])
        self.assertEqual("LAB-1", w.check_wait("LAB-3", "LAB-1")["upstream"])
        r = w.relations(["LAB-1", "LAB-2"])
        self.assertEqual(r["tasks"][0]["blocking"], ["LAB-2"])
        self.assertEqual(r["tasks"][1]["parent"], "LAB-1")
        self.assertEqual(r["tasks"][0]["children"], ["LAB-2"])

    def test_guard_read(self):
        self.init()
        w = mu.Workspace()
        for args in [
            ("issue", "delete"),
            ("issue", "subscriber", "add"),
            ("issue", "comment", "add"),
        ]:
            with self.assertRaises(ValueError):
                w.read(*args)

    def test_mentions(self):
        self.init()
        w = mu.Workspace()
        args = (w, "LAB-1", ["林", "安", "安"], ["前端=林", "后端=安", "服务=安"])
        preview = handoff.handoff(*args)
        self.assertEqual(self.fake.writes, [])
        self.assertNotIn("mention://", preview["拆单提醒"])
        self.fake.timeout = True
        handoff.handoff(*args, True)
        handoff.handoff(*args, True)
        self.assertEqual(len(self.fake.writes), 3)
        self.assertEqual(len(self.fake.comments), 1)
        self.assertEqual(self.fake.comments[0]["content"].count("mention://"), 2)
        self.assertEqual(len(w.detail("LAB-1")["subscribers"]), 2)

    def test_existing_mention(self):
        self.init()
        self.fake.comments = [
            {
                "issue_id": "i1",
                "content": "[@安](mention://member/u2) 请建子任务。",
                "author_id": "u3",
            }
        ]
        with self.assertRaises(ValueError):
            handoff.handoff(mu.Workspace(), "LAB-1", ["安"], ["前端=安"], True)
        self.assertFalse(self.fake.writes)

    def test_no_wrong_owner(self):
        self.init()
        with self.assertRaises(ValueError):
            handoff.handoff(mu.Workspace(), "LAB-2", ["安"], ["前端=林"], True)
        self.assertFalse(self.fake.writes)

    def test_group(self):
        self.init()
        params = (local.now() - dt.timedelta(hours=1), local.now(), 40, False)
        for name, pv in [("甲群", False), ("account", True)]:
            r = channels.read_group(name, *params, pv)
            self.assertNotIn("foobar", str(r))
            self.assertTrue(r["message_page_complete"])
        self.fake.dupe = True
        self.assertRaises(ValueError, channels.read_group, "甲群", *params)

    def test_base(self):
        self.init()
        r = channels.read_base(
            "https://sample.feishu.cn/base/b?table=t&view=v", None, None, False, []
        )
        self.assertEqual(r["view"], "v")
        self.assertEqual(r["record_count"], 1)

    def run_task_command(self, *args):
        buf = io.StringIO()
        with (
            patch.object(sys, "argv", ["multica.py", "tasks", *args]),
            contextlib.redirect_stdout(buf),
        ):
            mu.main()
        return buf.getvalue().strip()

    def rendered(self, *args):
        response = self.run_task_command(*args)
        line = response.splitlines()[-1]
        self.assertTrue(line.startswith("\ue200visualize\ue202"))
        self.assertTrue(line.endswith("\ue201"))
        path = Path(json.loads(line.split("\ue202")[1][:-1])["path"])
        self.assertTrue(path.is_absolute())
        self.assertTrue(path.is_file())
        self.assertNotIn("members", response)
        self.assertNotIn("|", response)
        data = path.read_text(encoding="utf-8")
        self.assertIn('class="viz-dotted-background"', data)
        self.assertNotIn("<table", data)
        return path, data

    def test_named_tasks_always_render_approved_card(self):
        self.init()
        first, data = self.rendered("--who", "安")
        self.assertIn("安 · 未结束任务", data)
        self.assertIn("LAB-2", data)
        self.assertIn("等待 LAB-1", data)
        self.assertNotIn("LAB-3", data)
        second, _ = self.rendered("--who", "安")
        self.assertNotEqual(first, second)
        self.assertTrue(first.is_relative_to(self.root))
        self.assertEqual(self.fake.writes, [])

    def test_empty_and_ambiguous_are_cards(self):
        self.init()
        _, ambiguous = self.rendered("--who", "夏")
        self.assertIn("账号待核实", ambiguous)
        self.assertNotIn("本次范围内未查到", ambiguous)
        _, empty = self.rendered("--who", "林", "--project", "订单")
        self.assertIn("未查到直接指派", empty)
        self.assertNotIn("LAB-4", empty)

    def test_card_destination_me_team_and_custom_style(self):
        self.init()
        m.apply(
            "update",
            {"卡片": {"分组": "按项目", "强调色": "紫", "密度": "紧凑", "字段": "优先级、前置"}},
        )
        path, data = self.rendered("--who", "me", "--card-dir", str(self.root / "display"))
        self.assertEqual(path.parent, self.root / "display")
        self.assertIn("负责人 周", data)
        self.assertIn('data-density="compact"', data)
        self.assertIn('data-accent="purple"', data)
        self.assertNotIn("创建人 ", data)
        target = self.root / "my-group.html"
        chosen, team = self.rendered(
            "--who", "team", "--roster-date", "2027-01-13", "--card", str(target)
        )
        self.assertEqual(chosen, target)
        for key in ("LAB-1", "LAB-2", "LAB-3"):
            self.assertIn(key, team)
        self.assertEqual(self.fake.writes, [])

    def test_json_analysis_still_provides_a_card(self):
        self.init()
        data = json.loads(self.run_task_command("--who", "安", "林", "--json"))
        self.assertEqual(len(data["members"]), 2)
        self.assertEqual(data["visualize"], render_card.reference(data["card"]))
        self.assertIn("LAB-3", Path(data["card"]).read_text(encoding="utf8"))

    def test_custom_card_cli_emits_a_reference(self):
        self.init()
        buf = io.StringIO()
        with (
            patch.object(sys, "argv", ["render_card.py", str(S / "assets/examples/tasks.json")]),
            contextlib.redirect_stdout(buf),
        ):
            render_card.main()
        reference = buf.getvalue().splitlines()[-1]
        path = Path(json.loads(reference.split("\ue202")[1][:-1])["path"])
        self.assertIn("DEMO-22", path.read_text(encoding="utf8"))

    def test_upgrade_preserves_custom_card_preferences(self):
        self.init()
        m.apply(
            "update", {"卡片": {"分组": "不分组", "强调色": "青", "自定义": "先展示需要协调的事项"}}
        )
        prefs = m.file("卡片").read_bytes()
        index = self.root / "AGENTS.md"
        index.write_text("原有项目规则\n" + m.START + "\n旧版索引\n" + m.END, encoding="utf8")
        m.apply("sync", {})
        self.assertIn("multica.py tasks", index.read_text(encoding="utf8"))
        self.assertTrue(index.read_text(encoding="utf8").startswith("原有项目规则"))
        self.assertEqual(prefs, m.file("卡片").read_bytes())

    def test_card_prefs(self):
        self.init()
        m.apply(
            "update",
            {
                "卡片": {
                    "分组": "按项目",
                    "排序": "截止优先",
                    "密度": "紧凑",
                    "强调色": "青",
                    "字段": "项目、截止日、前置",
                }
            },
        )
        r = mu.summarize(["team"], mu.Workspace(), False, day="2027-01-01")
        card = mu.card_data(r)
        content = render_card.render(card)
        for t in (
            'data-accent="teal"',
            'data-density="compact"',
            "LAB-2",
            "等待 LAB-1",
            "负责人 林",
        ):
            self.assertIn(t, content)
        self.assertNotIn("创建人", content)

    def test_card_examples(self):
        for f in (S / "assets/examples").glob("*.json"):
            c = render_card.render(json.loads(f.read_text()))
            self.assertNotIn("@@", c)
            self.assertNotIn("<button", c)
            self.assertNotIn("<script", c)
            self.assertLess(len(c.encode()), 990000)

    def test_card_html(self):
        self.assertNotIn("<script", render_card.fragment("<script>"))
        for url in (
            "javascript:alert(1)",
            "https://example.org/a?access_token=test",
            "https://example.org/a#token=1",
        ):
            self.assertRaises(ValueError, render_card.fragment, {"text": "x", "url": url})

    def post_progress(self, day, text, *args, key="LAB-1"):
        buffer = io.StringIO()
        with (
            patch.object(sys, "argv", ["progress.py", key, "--day", day, *args]),
            patch.object(sys, "stdin", io.StringIO(text)),
            contextlib.redirect_stdout(buffer),
        ):
            progress.main()
        return json.loads(buffer.getvalue())

    def test_yesterday_progress_comment_only(self):
        self.init()
        before = json.dumps(self.fake.issues)
        with patch.object(local, "now", return_value=dt.datetime(2026, 12, 28, 9)):
            receipt = self.post_progress("昨天", "导出接口开发完成，等待联调。", "--apply")
        self.assertEqual(
            self.fake.comments[0]["content"], "2026-12-27\n导出接口开发完成，等待联调。"
        )
        self.assertTrue(receipt["正文未变"])
        self.assertEqual(receipt["评论编号"], "note-1")
        self.assertEqual(before, json.dumps(self.fake.issues))
        self.assertEqual([e[0] for e in self.fake.writes], ["comment"])
        for cmd in self.fake.calls:
            self.assertNotIn("update", cmd)
            self.assertNotIn("edit-description", cmd)
            self.assertNotIn("导出接口开发完成", str(cmd))

    def test_preview_and_calendar_boundaries(self):
        self.init()
        with patch.object(local, "now", return_value=dt.datetime(2027, 1, 1, 0, 2)):
            receipt = self.post_progress("昨天", "完成测试。", "--time", "17:35")
            self.assertEqual(receipt["评论"], "2026-12-31 17:35\n完成测试。")
            self.assertEqual(progress.work_date("前天").isoformat(), "2026-12-30")
        with patch.object(local, "now", return_value=dt.datetime(2024, 3, 1, 17)):
            self.assertEqual(progress.work_date("昨天").isoformat(), "2024-02-29")
        self.assertFalse(self.fake.writes)

    def test_separate_dates_and_targets(self):
        self.init()
        with patch.object(local, "now", return_value=dt.datetime(2026, 12, 28, 10)):
            self.post_progress("昨天", "完成接口开发。", "--apply")
            self.post_progress("今天", "测试环境联调通过。", "--apply")
            self.post_progress("2026-12-25", "校验筛选项。", "--apply", key="LAB-2")
        self.assertEqual(
            [(c["issue_id"], c["content"].splitlines()[0]) for c in self.fake.comments],
            [("i1", "2026-12-27"), ("i1", "2026-12-28"), ("i2", "2026-12-25")],
        )
        self.assertEqual(len({e[1] for e in self.fake.writes}), 3)

    def test_progress_readback_after_timeout_and_duplicate(self):
        self.init()
        self.fake.timeout = True
        self.assertEqual(
            self.post_progress("今天", "完成权限校验。", "--apply")["结果"], "已追加并核验"
        )
        self.assertIn("已存在", self.post_progress("今天", "完成权限校验。", "--apply")["结果"])
        self.assertEqual(len(self.fake.writes), 1)
        self.assertEqual(len(self.fake.comments), 1)
        self.assertNotIn("mention://", self.fake.comments[0]["content"])

    def test_missing_comment_never_falls_back_to_body(self):
        self.init()
        with patch.object(progress, "execute", side_effect=RuntimeError("拒绝写入评论")) as add:
            with self.assertRaisesRegex(RuntimeError, "未查到"):
                self.post_progress("今天", "验证通过。", "--apply")
            add.assert_called_once()
            self.assertIn("comment", add.call_args.args[0])
            self.assertNotIn("update", add.call_args.args[0])
        self.assertFalse(self.fake.writes)

    def test_parallel_description_edit_detected_without_rollback(self):
        self.init()
        real = progress.execute

        def concurrent(cmd, **kw):
            res = real(cmd, **kw)
            self.fake.issues[0]["description"] = "第三方新增的原始需求"
            self.fake.issues[0]["description_revision"] += 1
            return res

        with patch.object(progress, "execute", side_effect=concurrent):
            with self.assertRaisesRegex(RuntimeError, "正文版本有变化"):
                self.post_progress("今天", "部署成功。", "--apply")
        self.assertEqual(self.fake.issues[0]["description"], "第三方新增的原始需求")
        self.assertEqual(len(self.fake.writes), 1)

    def test_progress_input_validation(self):
        self.init()
        with patch.object(local, "now", return_value=dt.datetime(2026, 12, 28, 9)):
            for day, note in [
                ("2027-01-01", "未来计划"),
                ("最近", "不清楚日期"),
                ("今天", ""),
                ("今天", "密码=placeholder"),
                ("今天", "2026-12-25\n旧日期"),
            ]:
                self.assertRaises(ValueError, self.post_progress, day, note, "--apply")
            self.assertRaises(
                ValueError, self.post_progress, "今天", "测试", "--time", "25:70", "--apply"
            )
        self.assertFalse(self.fake.writes)

    def test_progress_wrong_target(self):
        self.init()
        self.fake.issues[0]["workspace_id"] = "other"
        self.assertRaises(ValueError, self.post_progress, "今天", "已验证", "--apply")
        self.assertFalse(self.fake.writes)

    def test_body_lint_detects_progress_and_allows_requirements(self):
        for text in ("目前进度 60%", "接口已合并", "昨天完成了导出", "自测通过", "工作日志"):
            self.assertTrue(any("禁止把进度" in x["review"] for x in review_body.review(text)))
        self.assertFalse(review_body.review("允许用户按状态筛选订单。"))

    def test_review(self):
        self.assertFalse(review_body.review("只允许管理员导出近 30 天的订单。", "导出筛选后的订单"))
        for body in (
            "明天发布",
            "已完成联调",
            "负责人与小吴",
            "小林做",
            "优先级高",
            "@小李",
            "密码=secret",
        ):
            self.assertTrue(review_body.review(body, "导出接口", ["小林"]))

    def test_release_locations(self):
        for tool in bootstrap.REPOS:
            data = release_metadata(tool)
            for os_name in ("darwin", "windows", "linux"):
                for arch in ("amd64", "arm64"):
                    self.assertIn("sha256:", bootstrap.asset(tool, data, os_name, arch)["digest"])

    def test_windows_package(self):
        archive = self.root / "test.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("folder/sub/dws.exe", b"binary")
            z.writestr("../not-allowed", b"ignore")
        bootstrap.extract(archive, self.root / "dws.exe", "dws.exe", True)
        self.assertEqual((self.root / "dws.exe").read_bytes(), b"binary")
        self.assertFalse((self.root.parent / "not-allowed").exists())

    def test_corrupt_release(self):
        with (
            patch.object(bootstrap, "BIN", self.root / "bin"),
            patch.object(bootstrap, "locations", return_value=[]),
            patch.object(bootstrap, "OS", "linux"),
            patch.object(bootstrap, "CPU", "amd64"),
        ):

            def corrupt(url, f, cap):
                f.write(json.dumps(release_metadata("multica")).encode())
                return "invalid"

            with patch.object(bootstrap, "download", side_effect=corrupt):
                self.assertEqual(bootstrap.install("multica")["status"], "failed")
                self.assertFalse((self.root / "bin/multica").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
