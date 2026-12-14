# -*- coding: utf-8 -*-
"""模型共用运行时：起真实 gh-proxy、造真实异常、累计结论。

三个模型（passthrough / unreachable / capacity）只描述「验什么」；
起服务、打上游补丁、记账都在这里，三者共用一份。

两个实现要点：

1. `app/main.py` 在 import 阶段会 `requests.get` 拉首页与 favicon，这里与
   `tests/conftest.py` 一样先桩掉再导入。
2. 上游替身要打在 `ghproxy.requests.request` 上，而 `ghproxy.requests` 与
   `requests` 是同一个模块对象——补丁会波及模型自己发往本地服务的请求。
   因此先保存 `original_request`，出站请求只用它。
"""

# Standard Library
import logging
import socket
import sys
import threading
import time
from pathlib import Path

# Third Party Libraries
import requests
from werkzeug.serving import make_server

REPO = Path(__file__).resolve().parents[1]


class ImportTimeResponse:
    """只用于 import 阶段的占位响应，不参与任何断言。"""

    text = "<html><body>gh-proxy index</html></html>"
    content = b"\x00\x01favicon"


class Result:
    """结论累计：每条性质的违反次数、首个反例、跑过的组合数、是否超时。"""

    def __init__(self, properties):
        self.counts = {name: 0 for name in properties}
        self.first = {}
        self.total = 0
        self.incomplete = False

    def violate(self, name, detail):
        self.counts[name] += 1
        self.first.setdefault(name, detail)

    def tick(self, started, deadline):
        """记一个组合；超时则标记「无结论」并返回 False。"""
        if time.monotonic() - started > deadline:
            self.incomplete = True
            return False
        self.total += 1
        return True


def short(value, limit=40):
    """反例里的头值可能很长（Set-Cookie 4000 字符），只打印前若干字符。"""
    text = repr(value)
    return text if len(text) <= limit else f"{text[:limit]}…（共 {len(text)} 字符）"


def describe(status, headers, body):
    picked = sorted(k for k in headers if k != "Content-Length")
    return f"status={status} headers={picked} body={len(body)}B"


def load_app():
    original_get = requests.get
    requests.get = lambda *args, **kwargs: ImportTimeResponse()
    sys.path.insert(0, str(REPO))
    try:
        from app import main as ghproxy
    finally:
        requests.get = original_get
    ghproxy.white_list, ghproxy.black_list, ghproxy.pass_list = [], [], []
    ghproxy.jsdelivr = 0
    return ghproxy


def _start_silent_listener():
    """接受连接后永不响应，用来制造真实的 ReadTimeout。"""
    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen(64)
    port = server.getsockname()[1]

    def loop():
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            threading.Thread(target=conn.recv, args=(1,), daemon=True).start()

    threading.Thread(target=loop, daemon=True).start()
    return server, port


class Harness:
    """自起 gh-proxy + 上游替身 + 静默端点。

    出站请求（打自起服务、造真实异常）永远用 `original_request`，不受上游补丁影响。
    """

    def __init__(self):
        self.original_request = requests.request
        self.queue = []
        self.calls = []
        self.server = None
        self.thread = None
        self.silent = None
        self.silent_port = None
        self.base = ""

    def __enter__(self):
        ghproxy = load_app()
        logging.getLogger("werkzeug").setLevel(logging.ERROR)
        self.server = make_server("127.0.0.1", 0, ghproxy.app)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.silent, self.silent_port = _start_silent_listener()
        return self

    def __exit__(self, *exc_info):
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.silent.close()
        requests.request = self.original_request
        return False

    def fake_upstream(self, method=None, url=None, **kwargs):
        """上游替身：从队列里取一个预置响应，并记下应用传给上游的头。"""
        self.calls.append({"headers": kwargs.get("headers") or {}})
        return self.queue.pop(0)

    @staticmethod
    def raiser(exc):
        """上游替身：抛一个真实异常对象（类型与文本都不造假）。"""
        def _raiser(method=None, url=None, **kwargs):
            raise exc
        return _raiser

    def patch(self, replacement):
        requests.request = replacement

    def get(self, path, **kwargs):
        """打自起的 gh-proxy。"""
        return self.request("GET", path, **kwargs)

    def request(self, method, path, **kwargs):
        """打自起的 gh-proxy；永远用原始 requests.request，不受上游补丁影响。"""
        return self.original_request(method, self.base + path, **kwargs)
