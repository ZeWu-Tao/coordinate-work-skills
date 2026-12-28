import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

P = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(P / "skills" / "coordinate-work" / "scripts"))
import access
import channels
import feishu_auth as auth
import local

APP = "cli_testdemo"
FAKE = "example-local-placeholder"
MATCH = {"appId": APP, "brand": "feishu", "name": "company"}
OTHER = {"appId": "cli_demo2", "brand": "feishu", "name": "coordinate-work"}


class FakePoll:
    def __init__(self, url="https://accounts.feishu.cn/setup"):
        self.stdout = io.BytesIO(
            json.dumps(
                {
                    "event": "device_authorization",
                    "verification_uri_complete": url,
                    "expires_in": 500,
                    "test_extra": FAKE,
                }
            ).encode()
            + b"\n"
        )
        self.returncode = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def poll(self):
        return 0

    def kill(self):
        self.returncode = -1

    def communicate(self, timeout):
        return json.dumps({"success": True, "unprinted": FAKE}).encode(), None


class Extra(unittest.TestCase):
    def setUp(self):
        self.patch = patch.object(auth, "credentials", return_value=(APP, FAKE))
        self.patch.start()
        self.patch2 = patch.object(local, "find", side_effect=lambda x: x)
        self.patch2.start()
        local.cli.cache_clear()

    def tearDown(self):
        self.patch.stop()
        self.patch2.stop()
        local.cli.cache_clear()

    def test_new_profile_no_secret_in_arguments(self):
        with (
            patch.object(
                auth,
                "profiles",
                side_effect=[[OTHER], [OTHER, {**MATCH, "name": "coordinate-work-2"}]],
            ),
            patch.object(local, "help_text", return_value="--app-secret-stdin"),
            patch.object(subprocess, "run", return_value=SimpleNamespace(returncode=0)) as mock,
        ):
            self.assertEqual(auth.choose(create=True), ("coordinate-work-2", True))
            self.assertNotIn("--use", mock.call_args.args[0])
            self.assertNotIn(FAKE, repr(mock.call_args.args))
            self.assertEqual(mock.call_args.kwargs["input"].strip(), FAKE.encode())

    def test_existing_profile(self):
        with (
            patch.object(auth, "profiles", return_value=[OTHER, MATCH]),
            patch.object(subprocess, "run") as mock,
        ):
            self.assertEqual(auth.choose(create=True), ("company", False))
            self.assertRaises(RuntimeError, auth.choose, "coordinate-work", True)
            mock.assert_not_called()

    def test_ambiguous(self):
        with patch.object(auth, "profiles", return_value=[MATCH, {**MATCH, "name": "second"}]):
            self.assertRaises(RuntimeError, auth.choose)
            self.assertEqual(auth.choose("second"), ("second", False))

    def test_wrong_app(self):
        with patch.object(access, "execute", return_value=OTHER):
            self.assertRaises(RuntimeError, access.feishu, "company")
            self.assertRaises(RuntimeError, access.plan, "company", set(), True)

    def test_login_link_redaction(self):
        buf = io.StringIO()
        with (
            patch.object(subprocess, "Popen", return_value=FakePoll()),
            contextlib.redirect_stdout(buf),
        ):
            self.assertTrue(auth.grant("company", ["docx:document:readonly"]))
        self.assertNotIn(FAKE, buf.getvalue())
        self.assertIn("https://accounts.feishu.cn/", buf.getvalue())

    def test_wrong_login_site(self):
        with patch.object(
            subprocess, "Popen", return_value=FakePoll("https://feishu.cn.not-real.example/")
        ):
            self.assertRaises(RuntimeError, auth.grant, "company", ["docx:document:readonly"])

    def test_no_broad_scope(self):
        with patch.object(subprocess, "Popen") as mock:
            self.assertRaises(ValueError, auth.grant, "company", [])
            mock.assert_not_called()

    def test_login_completed(self):
        def staged():
            return [
                ({"feishu_open_id": "user-1"}, set()),
                ({"feishu_open_id": "user-1"}, {"docx:document:readonly"}),
            ]

        with (
            patch.object(auth, "choose", return_value=("company", False)),
            patch.object(
                auth,
                "execute",
                return_value={**MATCH, "identities": {"user": {"openId": "user-1"}}},
            ),
            patch.object(access, "feishu", side_effect=staged()),
            patch.object(
                access,
                "plan",
                return_value={"可合并申请": ["docx:document:readonly"], "已授权": []},
            ),
            patch.object(sys, "argv", ["feishu_auth.py", "login"]),
            patch.object(subprocess, "Popen", return_value=FakePoll()),
            contextlib.redirect_stdout(io.StringIO()) as buf,
        ):
            auth.main()
            self.assertNotIn(FAKE, buf.getvalue())
            self.assertTrue(json.loads(buf.getvalue().splitlines()[-1])["本人已验证"])

    def test_login_skip(self):
        with (
            patch.object(auth, "choose", return_value=("company", False)),
            patch.object(
                auth, "execute", return_value={**MATCH, "identities": {"user": {"openId": "u1"}}}
            ),
            patch.object(access, "feishu", return_value=({"feishu_open_id": "u1"}, {"scope:a:b"})),
            patch.object(access, "plan", return_value={"可合并申请": [], "已授权": ["scope:a:b"]}),
            patch.object(sys, "argv", ["feishu_auth.py", "login"]),
            patch.object(auth, "grant") as send,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            auth.main()
            send.assert_not_called()

    def test_owner_guard(self):
        with (
            patch.dict(local.CFG, {"feishu_open_id": "me", "feishu_profile": "company"}),
            patch.object(channels, "fei_identity"),
        ):
            for uid in ("me", "else"):
                with patch.object(
                    channels,
                    "execute",
                    return_value={
                        "data": {"metas": [{"owner_id": uid, "doc_token": "f", "doc_type": "docx"}]}
                    },
                ) as cmd:
                    self.assertEqual(channels.confirm_owner("docx", "f")["本人所有"], uid == "me")
                    args = cmd.call_args.args[0]
                    self.assertEqual(args[args.index("--as") + 1], "user")
            with patch.object(channels, "execute", return_value={"data": {"metas": []}}):
                self.assertRaises(RuntimeError, channels.confirm_owner, "docx", "f")


class WithoutCredentials(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        import tempfile

        self.private = (
            Path(self.stack.enter_context(tempfile.TemporaryDirectory())) / "private.json"
        )
        self.stack.enter_context(patch.object(auth, "CONFIG", self.private))
        self.stack.enter_context(patch.dict(os.environ, {"COORDINATE_WORK_FEISHU_CONFIG": ""}))
        self.stack.enter_context(patch.object(auth, "cli", return_value=["lark-cli"]))

    def test_existing_company_app(self):
        with patch.object(auth, "profiles", return_value=[MATCH]):
            self.assertEqual(auth.choose(create=True), ("company", False))

    def test_no_profile_no_write(self):
        with (
            patch.object(auth, "profiles", return_value=[]),
            patch.object(subprocess, "run") as run,
        ):
            self.assertRaises(RuntimeError, auth.choose, "", True)
            run.assert_not_called()

    def test_ambiguous_candidates(self):
        with patch.object(auth, "profiles", return_value=[MATCH, OTHER]):
            self.assertRaises(RuntimeError, auth.choose, "", True)
            self.assertEqual(auth.choose("company"), ("company", False))

    def test_provisioned_file(self):
        external = self.private.parent / "external.json"
        os.environ["COORDINATE_WORK_FEISHU_CONFIG"] = str(external)
        self.assertRaises(RuntimeError, auth.credentials)
        external.write_text(json.dumps({"APP_ID": APP, "APP_SECRET": FAKE}))
        self.assertEqual(auth.credentials(), (APP, FAKE))
        self.assertRaises(RuntimeError, auth.check_app, OTHER)
        auth.check_app(MATCH)

    def test_personal_verification_link(self):
        with (
            patch.object(subprocess, "Popen", return_value=FakePoll()),
            contextlib.redirect_stdout(io.StringIO()) as buf,
        ):
            self.assertTrue(auth.grant("company", ["docx:document:readonly"]))
            self.assertNotIn(FAKE, buf.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
