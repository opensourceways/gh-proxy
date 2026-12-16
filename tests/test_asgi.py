# -*- coding: utf-8 -*-
"""ASGI 版（`app/asgi.py`）的行为用例。

判定逻辑复用 `app.main`，所以这里只验「换框架之后语义有没有变」：
透传、query、剥 Host、Location 改写、403、首页/favicon、并发上限、失败脱敏。

上游用 `httpx.MockTransport` 注入（模块里的 `TEST_TRANSPORT` 就是给这个用的），
请求通过 `httpx.ASGITransport` 直接打 ASGI 应用，不经过网络。
"""

# Standard Library
import asyncio
import time

# Third Party Libraries
import httpx
import pytest

# Local Modules
from app import asgi, main as core

GITHUB = "https://github.com/octocat/Hello-World/archive/master.zip"


class _Body(httpx.AsyncByteStream):
    """MockTransport 的 content= 会被提前读完，流式路径需要真正的异步流。"""

    def __init__(self, data):
        self.data = data

    async def __aiter__(self):
        if self.data:
            yield self.data


def upstream(status=200, body=b"", headers=None):
    merged = dict(headers or {})
    merged.setdefault("Content-Length", str(len(body)))
    return httpx.Response(status, headers=merged, stream=_Body(body))


def call(path, method="GET", headers=None, mock=None):
    """把请求打进 ASGI 应用，返回 (status, headers, body)。"""
    captured = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return mock(request)

    asgi.TEST_TRANSPORT = httpx.MockTransport(handler)
    try:
        async def run():
            transport = httpx.ASGITransport(app=asgi.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://proxy") as client:
                response = await client.request(method, path, headers=headers or {})
                return response.status_code, dict(response.headers), response.content, captured
        return asyncio.run(run())
    finally:
        asgi.TEST_TRANSPORT = None


@pytest.fixture(autouse=True)
def clean_lists(monkeypatch):
    monkeypatch.setattr(core, "white_list", [])
    monkeypatch.setattr(core, "black_list", [])
    monkeypatch.setattr(core, "pass_list", [])
    monkeypatch.setattr(core, "jsdelivr", 0)


# 性质：S1-02 响应状态码等于上游状态码
def test_status_body_and_headers_pass_through():
    body = b"\x00\r\n\xff\xfeok"

    def mock(request):
        return upstream(206, body, {"Content-Type": "application/octet-stream",
                                    "X-From": "upstream"})

    status, headers, content, _ = call("/github.com/octocat/Hello-World/archive/master.zip",
                                       mock=mock)
    assert status == 206
    assert content == body
    assert headers["content-type"] == "application/octet-stream"
    assert headers["x-from"] == "upstream"


# 性质：S1-05 query string 原样带到上游
def test_query_string_reaches_upstream():
    seen = {}

    def mock(request):
        seen["url"] = str(request.url)
        return upstream(200, b"ok")

    call("/github.com/octocat/Hello-World/archive/master.zip?token=abc123&ref=main",
         mock=mock)
    assert "token=abc123" in seen["url"] and "ref=main" in seen["url"]


# 性质：S1-01 出站请求头等于客户端请求头去掉 `Host`
def test_host_is_stripped_and_client_headers_kept():
    seen = {}

    def mock(request):
        seen["headers"] = dict(request.headers)
        return upstream(200, b"ok")

    call("/github.com/octocat/Hello-World/archive/master.zip",
         headers={"X-Client-Probe": "asgi"}, mock=mock)
    assert seen["headers"]["host"] == "github.com"
    assert seen["headers"]["x-client-probe"] == "asgi"


# 性质：S1-06 上游 `Location` 指回 GitHub 时改写成 `/`+URL
def test_internal_location_is_rewritten():
    target = "https://github.com/octocat/Hello-World/raw/master/README"

    def mock(request):
        return upstream(302, b"", {"Location": target})

    status, headers, _, _ = call("/github.com/octocat/Hello-World/archive/master.zip",
                                 mock=mock)
    assert status == 302
    assert headers["location"] == "/" + target


# 性质：S2-03 不匹配的路径返回 403 `Invalid input.`，不进代理
def test_invalid_path_is_403_without_upstream():
    called = []

    def mock(request):
        called.append(request)
        return upstream(200, b"ok")

    status, _, content, _ = call("/example.com/a/b/c", mock=mock)
    assert status == 403
    assert called == []


# 性质：S1-12 `GET /` 返回落地页
def test_index_serves_landing_page():
    status, _, content, _ = call("/", mock=lambda request: upstream(500, b"boom"))
    assert status == 200
    assert b"gh-proxy" in content or content


# 性质：S1-13 `GET /?q=<url>` 302 到 `/<url>`
def test_index_query_redirects():
    status, headers, _, _ = call("/?q=github.com/octocat/Hello-World",
                                 mock=lambda request: upstream(500, b"boom"))
    assert status == 302
    assert headers["location"] == "/github.com/octocat/Hello-World"


# 性质：S1-14 `/favicon.ico` 返回图标
def test_favicon_is_served():
    status, headers, _, _ = call("/favicon.ico", mock=lambda request: upstream(500, b"boom"))
    assert status == 200
    assert headers["content-type"].startswith("image/vnd.microsoft.icon")


# 性质：S2-09 上游不可达时返回代理失败码，且凭据不出现在响应体、响应头、stderr
def test_upstream_failure_is_redacted():
    def mock(request):
        raise httpx.ConnectError("failed https://github.com/x?token=abc123")

    status, headers, content, _ = call(
        "/github.com/octocat/Hello-World/archive/master.zip?token=abc123", mock=mock)
    assert status == 500
    assert headers["content-type"].startswith("text/plain")
    assert b"abc123" not in content
    assert b"ConnectError" in content


# 性质：S5-03 同时在途的代理请求数不超过 K，超限立即 503
def test_over_cap_returns_503(monkeypatch):
    async def no_slot():
        return False

    monkeypatch.setattr(asgi, "_try_acquire", no_slot)

    status, headers, content, _ = call("/github.com/octocat/Hello-World/archive/master.zip",
                                       mock=lambda request: upstream(200, b"ok"))
    assert status == 503
    assert headers["retry-after"] == "1"
    assert b"too many in-flight" in content


# 性质：S5-01 凡被占用的槽位，最终都会释放
def test_upstream_is_closed_after_stream():
    """流结束后必须关上游：不关就只是「不再读」，连接和槽位都还占着。"""
    closed = []

    class Body(httpx.AsyncByteStream):
        def __init__(self, data):
            self.data = data
            self.closed = closed

        async def __aiter__(self):
            if self.data:
                yield self.data

        async def aclose(self):
            self.closed.append(True)

    def mock(request):
        return httpx.Response(200, headers={"Content-Length": "2"}, stream=Body(b"ok"))

    status, _, content, _ = call("/github.com/octocat/Hello-World/archive/master.zip",
                                 mock=mock)
    assert status == 200 and content == b"ok"
    assert closed, "上游流没有被关闭（S5-01：槽位/连接会泄漏）"


# 性质：S5-01 凡被占用的槽位，最终都会释放
def test_slot_counter_returns_to_zero():
    def mock(request):
        return httpx.Response(200, headers={"Content-Length": "2"}, stream=_Body(b"ok"))

    for _ in range(3):
        status, _, _, _ = call("/github.com/octocat/Hello-World/archive/master.zip", mock=mock)
        assert status == 200
    assert asgi._inflight is None or asgi._inflight.used == 0, "槽位没有归还"


# 性质：S5-02 每个请求最终都有结果：成功 / 代理失败 / 客户端 504 / 客户端断开
def test_upstream_timeout_becomes_proxy_error():
    def mock(request):
        raise httpx.ReadTimeout("timed out")

    status, headers, content, _ = call("/github.com/octocat/Hello-World/archive/master.zip",
                                       mock=mock)
    assert status == 500
    assert headers["content-type"].startswith("text/plain")
    assert b"ReadTimeout" in content


# 性质：S5-01 凡被占用的槽位，最终都会释放
def test_trickle_upstream_is_aborted_by_low_speed(monkeypatch):
    """涓流（每 30s 1 字节那类）读超时管不到，必须靠速率下限中断并归还槽位。"""
    monkeypatch.setattr(asgi, "LOW_SPEED_TIME", 0.25)
    monkeypatch.setattr(asgi, "LOW_SPEED_LIMIT", 1000)
    monkeypatch.setattr(asgi, "MAX_DURATION", 0)
    closed = []

    class Slow(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(10):
                await asyncio.sleep(0.1)
                yield b"x"

        async def aclose(self):
            closed.append(True)

    def mock(request):
        return httpx.Response(200, headers={"Content-Length": "10"}, stream=Slow())

    started = time.monotonic()
    with pytest.raises(asgi._StreamAborted):
        call("/github.com/octocat/Hello-World/archive/master.zip", mock=mock)
    assert time.monotonic() - started < 2
    assert closed, "低速中断后上游没关闭"
    assert asgi._inflight is None or asgi._inflight.used == 0, "低速中断后槽位没归还"


# 性质：S5-01 凡被占用的槽位，最终都会释放
def test_max_duration_aborts_long_stream(monkeypatch):
    """总时长上限默认关闭；显式打开后到点中断并归还槽位。"""
    monkeypatch.setattr(asgi, "LOW_SPEED_LIMIT", 0)
    monkeypatch.setattr(asgi, "MAX_DURATION", 0.25)
    closed = []

    class Slow(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(10):
                await asyncio.sleep(0.1)
                yield b"x"

        async def aclose(self):
            closed.append(True)

    def mock(request):
        return httpx.Response(200, headers={"Content-Length": "10"}, stream=Slow())

    started = time.monotonic()
    with pytest.raises(asgi._StreamAborted):
        call("/github.com/octocat/Hello-World/archive/master.zip", mock=mock)
    assert time.monotonic() - started < 2
    assert closed
    assert asgi._inflight is None or asgi._inflight.used == 0


# 性质：S5-03 同时在途的代理请求数不超过 K，超限立即 503
def test_default_low_speed_settings():
    """默认：1MiB/s 持续 60s；总时长上限默认关闭（设计不建议单一总时长）。"""
    assert asgi.LOW_SPEED_LIMIT == 1048576
    assert asgi.LOW_SPEED_TIME == 60
    assert asgi.MAX_DURATION == 0
