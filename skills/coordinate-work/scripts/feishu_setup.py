"""Local, one-use credential entry for the official Feishu CLI. No values are printed."""

import getpass
import json
import os
import re
import secrets
import sys
import threading
import warnings
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

from local import ROOT, run

TIMEOUT = 600
FORM = ROOT / "assets" / "feishu-setup.html"


def valid_pair(app_id, secret):
    return bool(
        isinstance(app_id, str)
        and isinstance(secret, str)
        and re.fullmatch(r"cli_[A-Za-z0-9_-]{1,96}", app_id)
        and re.fullmatch(r"[!-~]{16,256}", secret)
    )


class LocalForm(ThreadingHTTPServer):
    """Listen on IPv4 loopback only. Ignore generic HTTP errors rather than logging input."""

    allow_reuse_address = False

    def __init__(self, *, panel=False):
        self.panel = panel
        self.loaded = False
        self.template = FORM.read_text(encoding="utf-8")
        self.route = "/" + secrets.token_urlsafe(24)
        self.nonce = secrets.token_urlsafe(32)
        self.done = threading.Event()
        self.lock = threading.Lock()
        self.result = None
        super().__init__(("127.0.0.1", 0), FormHandler)
        self.host = "127.0.0.1:" + str(self.server_port)
        self.origin = "http://" + self.host
        self.url = self.origin + self.route

    def announce(self):
        if self.panel:
            event = {
                "event": "feishu_form_ready",
                "open_in_codex": {
                    "placement": "right",
                    "target": {"type": "browser", "url": self.url},
                },
                "有效秒数": TIMEOUT,
                "提示": "Agent 现在调用 open_in_codex 打开当前会话右侧填写页。不要只把链接发给用户。",
            }
        else:
            event = {
                "本机填写页": self.url,
                "有效秒数": TIMEOUT,
                "提示": "只在本人电脑打开，填好后自动继续。不要在聊天里发送凭据。",
            }
        print(json.dumps(event, ensure_ascii=False), flush=True)

    def form_loaded(self):
        if self.panel:
            with self.lock:
                if not self.loaded and not self.done.is_set():
                    self.loaded = True
                    print(json.dumps({"event": "feishu_form_loaded"}), flush=True)

    def handle_error(self, request, client_address):
        # Never print request headers, bodies or tracebacks containing user input.
        return


class FormHandler(BaseHTTPRequestHandler):
    timeout = 5
    server_version = "LocalSetup"
    sys_version = ""

    def log_message(self, *args):
        return

    def respond(self, status, message, form=False):
        if form:
            body = self.server.template.replace("@@NONCE@@", self.server.nonce).replace(
                "@@ERROR@@", message
            )
        else:
            body = message
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header(
            "Content-Type", ("text/html" if form else "text/plain") + "; charset=utf-8"
        )
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def ok(self):
        return (
            self.headers.get("Host") == self.server.host
            and self.path == self.server.route
            and not self.server.done.is_set()
        )

    def do_GET(self):
        if not self.ok():
            return self.respond(404, "链接已失效，请回到助手重新开始。")
        self.respond(200, "", True)
        self.server.form_loaded()

    def do_POST(self):
        if (
            not self.ok()
            or self.headers.get("Origin") != self.server.origin
            or self.headers.get_content_type() != "application/x-www-form-urlencoded"
            or self.headers.get("Transfer-Encoding") is not None
        ):
            return self.respond(403, "本次请求未接受，请直接打开助手给出的本机链接。")
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                raise ValueError
            data = parse_qs(
                self.rfile.read(length).decode("utf8"), keep_blank_values=True, max_num_fields=4
            )
        except (ValueError, UnicodeError):
            return self.respond(400, "表单无效，请重新填写。", True)
        if data.get("nonce") != [self.server.nonce] or any(len(v) != 1 for v in data.values()):
            return self.respond(403, "表单已失效。")
        cancel = data.get("action") == ["cancel"]
        pair = (data.get("app_id", [""])[0].strip(), data.get("app_secret", [""])[0].strip())
        if not cancel and not valid_pair(*pair):
            return self.respond(400, "请检查 App ID 的 cli_ 前缀和 App Secret 的格式。", True)
        with self.server.lock:
            if self.server.done.is_set():
                return self.respond(410, "本次填写已结束。")
            self.server.result = None if cancel else pair
            try:
                self.respond(
                    200,
                    "已取消，可以关闭此页。"
                    if cancel
                    else "已收到。请回到助手对话，继续完成飞书个人授权。",
                )
            finally:
                self.server.done.set()


def collect(mode="browser"):
    if mode == "terminal":
        if not sys.stdin.isatty() or not sys.stderr.isatty():
            raise RuntimeError(
                "需要由本人操作的交互终端，不能通过管道或聊天收集密钥。请用本机填写页。"
            )
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                pair = (
                    input("飞书 App ID ").strip(),
                    getpass.getpass("飞书 App Secret（输入不显示） ").strip(),
                )
        except getpass.GetPassWarning:
            raise RuntimeError("此终端不能隐藏输入，已停止。请改用本机填写页。") from None
        except (EOFError, KeyboardInterrupt):
            raise RuntimeError("已取消本次配置。") from None
        if not valid_pair(*pair):
            raise ValueError("应用凭据格式不正确，请在本机重新填写。")
        return pair
    try:
        server = LocalForm(panel=mode == "codex")
    except OSError:
        raise RuntimeError("本机填写页启动失败，请检查本地端口或使用本人终端模式。") from None
    with server:
        worker = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True
        )
        worker.start()
        try:
            server.announce()
            if mode == "browser":
                try:
                    webbrowser.open_new_tab(server.url)
                except (OSError, webbrowser.Error):
                    pass  # The employee can still open the printed loopback URL.
            if not server.done.wait(TIMEOUT):
                raise RuntimeError("本机填写页已超时，未写入配置。需要时重新执行接入脚本。")
            if not server.result:
                raise RuntimeError("本人已取消，未创建飞书配置。")
            return server.result
        finally:
            server.shutdown()
            worker.join()
            server.result = None


def main():
    import feishu_auth

    feishu_auth.main(setup=True)


if __name__ == "__main__":
    if os.name != "nt":
        os.umask(0o077)
    run(main)
