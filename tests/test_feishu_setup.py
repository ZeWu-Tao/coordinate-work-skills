"""Offline tests for the single-use setup page and profile selection."""

import http.client
import io
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/coordinate-work/scripts"))
import feishu_auth as auth
import feishu_setup as setup
import local

TEST_ID = "cli_demo"
DUMMY = "local-fixture-value"
EXISTING = {"name": "my-company", "brand": "feishu", "appId": TEST_ID}


class LocalPageTests(unittest.TestCase):
    def setUp(self):
        self.server = setup.LocalForm()
        self.worker = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        self.worker.start()

    def tearDown(self):
        self.server.shutdown()
        self.worker.join()
        self.server.server_close()

    def request(self, method="GET", path=None, origin=None, form=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            conn.request(
                method,
                path or self.server.route,
                body=urlencode(form or {}),
                headers={
                    "Origin": origin or self.server.origin,
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            reply = conn.getresponse()
            data = reply.read().decode("utf8")
            self.assertEqual(reply.getheader("Cache-Control"), "no-store")
            self.assertNotIn(DUMMY, data)
            return reply.status, data
        finally:
            conn.close()

    def fields(self):
        return {
            "app_id": TEST_ID,
            "app_secret": DUMMY,
            "nonce": self.server.nonce,
            "action": "save",
        }

    def test_once_only_and_no_echo(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        status, page = self.request()
        self.assertEqual(status, 200)
        self.assertIn('type="password"', page)
        self.assertIn('method="post"', page)
        self.assertIn(self.server.nonce, page)
        self.assertNotIn("@@", page)
        self.assertEqual(self.request("POST", form=self.fields())[0], 200)
        self.assertTrue(self.server.done.wait(1))
        self.assertEqual(self.server.result, (TEST_ID, DUMMY))
        self.assertNotEqual(self.request("POST", form=self.fields())[0], 200)

    def test_only_expected_origin_and_nonce(self):
        self.assertEqual(self.request(path="/")[0], 404)
        self.assertEqual(
            self.request("POST", origin="https://example.org", form=self.fields())[0], 403
        )
        self.assertEqual(self.request("POST", form=dict(self.fields(), nonce="no"))[0], 403)
        self.assertFalse(self.server.done.is_set())
        self.assertIsNone(self.server.result)

    def test_reject_bad_values_and_allow_retry(self):
        for field, value in (("app_id", "incorrect"), ("app_secret", "short")):
            status, page = self.request("POST", form={**self.fields(), field: value})
            self.assertEqual(status, 400)
            self.assertIn("请检查", page)
            self.assertFalse(self.server.done.is_set())
        self.assertEqual(self.request("POST", form=self.fields())[0], 200)

    def test_cancel_does_not_keep_values(self):
        self.assertEqual(self.request("POST", form=dict(self.fields(), action="cancel"))[0], 200)
        self.assertTrue(self.server.done.wait(1))
        self.assertIsNone(self.server.result)


class EntryTests(unittest.TestCase):
    def test_new_employee_supplies_app_once(self):
        with (
            patch.object(auth, "credentials", return_value=(None, None)),
            patch.object(auth, "collect", return_value=(TEST_ID, DUMMY)) as collect,
            patch.object(
                auth, "profiles", side_effect=[[], [], [{**EXISTING, "name": "coordinate-work"}]]
            ),
            patch.object(auth, "cli", return_value=["lark-cli"]),
            patch.object(local, "help_text", return_value="--app-secret-stdin"),
            patch.object(
                auth.subprocess, "run", return_value=SimpleNamespace(returncode=0)
            ) as proc,
        ):
            name, created = auth.choose(create=True, entry="browser")
            self.assertEqual((name, created), ("coordinate-work", True))
            collect.assert_called_once_with("browser")
            self.assertNotIn(DUMMY, repr(proc.call_args.args))
            self.assertEqual(proc.call_args.kwargs["input"].decode().strip(), DUMMY)

    def test_existing_employee_and_read_only_do_not_prompt(self):
        with (
            patch.object(auth, "credentials", return_value=(None, None)),
            patch.object(auth, "profiles", side_effect=[[EXISTING], []]),
            patch.object(auth, "collect") as collect,
            patch.object(auth, "cli", return_value=["lark-cli"]),
        ):
            self.assertEqual(auth.choose(create=True, entry="browser"), ("my-company", False))
            self.assertRaises(RuntimeError, auth.choose, create=False, entry="browser")
            collect.assert_not_called()

    def test_prompt_can_be_cancelled(self):
        with (
            patch.object(auth, "credentials", return_value=(None, None)),
            patch.object(auth, "profiles", return_value=[]),
            patch.object(auth, "collect", side_effect=RuntimeError("已取消")),
            patch.object(auth.subprocess, "run") as proc,
        ):
            self.assertRaises(RuntimeError, auth.choose, create=True, entry="link")
            proc.assert_not_called()

    def test_automatic_form_timeout(self):
        with patch.object(setup, "TIMEOUT", 0.01), patch.object(sys, "stdout", io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "超时"):
                setup.collect("link")

    def test_terminal_does_not_read_piped_secrets(self):
        with patch.object(sys, "stdin", io.StringIO(DUMMY)):
            with self.assertRaisesRegex(RuntimeError, "交互终端"):
                setup.collect("terminal")


if __name__ == "__main__":
    unittest.main()
