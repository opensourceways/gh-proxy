# -*- coding: utf-8 -*-
"""穷举矩阵的运行时：起真实 gh-proxy、上游替身、静默端点。

这不是形式化验证，是**有界穷举测试**——只在枚举到的点上给结论，枚举之外什么都没有。
它放在 `tests/` 里，跑在 pytest job；形式化的东西（Z3 证明、TLA+ 模型检测）在 `formal/`。

两个实现要点：

1. `app/main.py` 在 import 阶段会 `requests.get` 拉首页与 favicon，这里与 `tests/conftest.py`
   一样先桩掉再导入。
2. 上游替身要打在 `ghproxy._new_session`（回源 Session 工厂）上，测试期间
   `requests.request` 本身不被改动，出站请求照常使用。
"""

# Standard Library
import logging
import socket
import sys
import threading
from pathlib import Path

# Third Party Libraries
import requests
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class ImportTimeResponse:
    """只用于 import 阶段的占位响应，不参与任何断言。"""

    text = "<html><body>gh-proxy index</html></html>"
    content = b"\x00\x01favicon"


class FakeUpstream:
    """上游替身：状态、头、body 全部由调用方给，body 长度与 Content-Length 一致。"""

    def __init__(self, status, headers, body):
        self._content = body
        self._content_consumed = True
        self.status_code = status
        self.headers = requests.structures.CaseInsensitiveDict(headers)
        self.raw = None


def short(value, limit=40):
    """反例里的头值可能很长（Set-Cookie 4000 字符），只打印前若干字符。"""
    text = repr(value)
    return text if len(text) <= limit else f"{text[:limit]}…（共 {len(text)} 字符）"


def describe(status, headers, body):
    picked = sorted(k for k in headers if k != "Content-Length")
    return f"status={status} headers={picked} body={len(body)}B"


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


class FakeSession:
    """把上游替身函数包装成 Session 的形状（request/close），供替换 _new_session 用。"""

    def __init__(self, func):
        self._func = func

    def request(self, **kwargs):
        return self._func(**kwargs)

    def close(self):
        pass


class Harness:
    """自起 gh-proxy + 上游替身 + 静默端点；出站请求永远用原始 requests。"""

    def __init__(self):
        self.original_request = requests.request
        self.original_new_session = None
        self.ghproxy = None
        self.queue = []
        self.calls = []
        self.server = None
        self.thread = None
        self.silent = None
        self.silent_port = None
        self.base = ""

    def __enter__(self):
        original_get = requests.get
        requests.get = lambda *args, **kwargs: ImportTimeResponse()
        try:
            from app import main as ghproxy
        finally:
            requests.get = original_get
        ghproxy.white_list, ghproxy.black_list, ghproxy.pass_list = [], [], []
        ghproxy.jsdelivr = 0
        self.ghproxy = ghproxy
        self.original_new_session = ghproxy._new_session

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
        self.ghproxy._new_session = self.original_new_session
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
        """把上游替身（fake_upstream / raiser）装到回源 Session 工厂上。"""
        self.ghproxy._new_session = lambda: FakeSession(replacement)

    def request(self, method, path, **kwargs):
        return self.original_request(method, self.base + path, **kwargs)

    def get(self, path, **kwargs):
        return self.request("GET", path, **kwargs)
