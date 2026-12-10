# -*- coding: utf-8 -*-
"""自起服务：用 werkzeug 在本地端口起 gh-proxy 本体，用真实 HTTP 请求打它。

与 `client` fixture 的区别：`client` 是 Flask 的 in-process test client，不经过
socket；这里真的监听 127.0.0.1，请求走完整的 HTTP 解析、响应写出与流式转发路径。
上游仍然由假响应顶替（不联网），因为本仓库只测自己。
"""

# Standard Library
import threading

# Third Party Libraries
import pytest
import requests
from werkzeug.serving import make_server

from app import main as ghproxy


class FakeUpstream:
    """最小上游替身：状态、body、头固定，供 proxy() 的流式读取消费。"""

    def __init__(self, body=b"", status=200, headers=None):
        self._content = body
        self._content_consumed = True
        self.status_code = status
        self.headers = requests.structures.CaseInsensitiveDict(headers or {})
        self.raw = None


@pytest.fixture
def self_hosted(monkeypatch):
    """起一个真实的 gh-proxy 进程内服务，返回 (base_url, 预设响应队列)。"""
    responses = []
    calls = []

    def fake_request(method=None, url=None, **kwargs):
        calls.append({"url": url, "headers": kwargs.get("headers")})
        if not responses:
            raise AssertionError("测试没有预置上游响应")
        return responses.pop(0)

    monkeypatch.setattr(ghproxy.requests, "request", fake_request)
    server = make_server("127.0.0.1", 0, ghproxy.app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", responses, calls
    finally:
        server.shutdown()
        thread.join(timeout=5)


# 意图：09
def test_self_hosted_upstream_401_is_passed_through(self_hosted):
    base, responses, _ = self_hosted
    responses.append(
        FakeUpstream(
            body=b"Repository not found.",
            status=401,
            headers={"WWW-Authenticate": 'Basic realm="GitHub"', "Set-Cookie": "big=" + "x" * 4000},
        )
    )

    resp = requests.get(f"{base}/github.com/octocat/Hello-World/archive/master.zip", timeout=10)

    assert resp.status_code == 401
    assert resp.content == b"Repository not found."
    assert resp.headers["WWW-Authenticate"] == 'Basic realm="GitHub"'
    assert resp.headers["Set-Cookie"].startswith("big=")


# 意图：05
def test_self_hosted_keeps_query_string(self_hosted):
    base, responses, calls = self_hosted
    responses.append(FakeUpstream(body=b"ok"))

    requests.get(f"{base}/github.com/octocat/Hello-World/archive/master.zip?token=t", timeout=10)

    assert calls[0]["url"].endswith("?token=t")


# 意图：08
def test_self_hosted_redirects_when_over_size_limit(self_hosted, monkeypatch):
    base, responses, _ = self_hosted
    monkeypatch.setattr(ghproxy, "size_limit", 10)
    responses.append(FakeUpstream(headers={"Content-Length": "100"}))

    resp = requests.get(
        f"{base}/github.com/octocat/Hello-World/archive/master.zip",
        allow_redirects=False, timeout=10,
    )

    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/archive/master.zip")
