# -*- coding: utf-8 -*-
"""gh-proxy 单测公共设施。

`app/main.py` 在 import 阶段就会 requests.get 拉首页与 favicon（ASSET_URL），
测试环境不能依赖外网，因此先在 conftest 里桩掉 requests.get，再导入模块。
"""

# Standard Library
import sys
import threading
from pathlib import Path

# Third Party Libraries
import pytest
import requests
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class _ImportTimeResponse:
    """只用于 import 阶段的占位响应，不参与任何断言。"""

    text = "<html><body>gh-proxy index</body></html>"
    content = b"\x00\x01favicon"


_original_get = requests.get
# 用例会 monkeypatch ghproxy.requests.request（同一个模块对象），
# 自起服务自己的出站请求必须绕开这个补丁，否则测的是假上游而不是真实 HTTP。
_original_request = requests.request
requests.get = lambda *args, **kwargs: _ImportTimeResponse()
try:
    from app import main as ghproxy  # noqa: E402  pylint: disable=wrong-import-position
finally:
    requests.get = _original_get


class _RealResponse:
    """把 requests 的响应适配成 Flask test client 的字段（.data/.status_code/.headers）。"""

    def __init__(self, response):
        self._response = response

    @property
    def status_code(self):
        return self._response.status_code

    @property
    def data(self):
        return self._response.content

    @property
    def text(self):
        return self._response.text

    @property
    def headers(self):
        return self._response.headers

    def json(self):
        return self._response.json()


class _RealClient:
    """真的连 127.0.0.1 上的 gh-proxy，而不是 Flask 的 in-process test client。"""

    def __init__(self, base):
        self.base = base

    def _request(self, method, path, **kwargs):
        kwargs.setdefault("allow_redirects", False)
        return _RealResponse(_original_request(method, self.base + path, timeout=10, **kwargs))

    def get(self, path, **kwargs):
        return self._request("GET", path, **kwargs)

    def post(self, path, **kwargs):
        return self._request("POST", path, **kwargs)


@pytest.fixture
def client():
    """起一个真实的 gh-proxy 进程内服务；用例通过 socket 打它，不走 in-process client。"""
    server = make_server("127.0.0.1", 0, ghproxy.app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield _RealClient(f"http://127.0.0.1:{server.server_port}")
    finally:
        server.shutdown()
        thread.join(timeout=5)


@pytest.fixture
def gh(monkeypatch):
    """每个用例都从干净的访问控制状态开始。"""
    monkeypatch.setattr(ghproxy, "white_list", [])
    monkeypatch.setattr(ghproxy, "black_list", [])
    monkeypatch.setattr(ghproxy, "pass_list", [])
    monkeypatch.setattr(ghproxy, "jsdelivr", 0)
    return ghproxy
