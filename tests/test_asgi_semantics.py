# -*- coding: utf-8 -*-
"""ASGI 版的补齐用例：Flask 版已有、ASGI 版原来只测了一部分。

每条用例尽量从 HTTP/ASGI 边界进，不打桩应用内部函数；上游用 MockTransport 注入。
S1-15 / S1-16 是 Flask requests 兼容层独有（`iter_content`），ASGI 不走那条路径。
"""

# Standard Library
import asyncio

# Third Party Libraries
import httpx
import pytest

# Local Modules
from app import asgi, main as core
from test_asgi import _Body, call, upstream


@pytest.fixture(autouse=True)
def clean_lists(monkeypatch):
    for name, value in (("white_list", []), ("black_list", []), ("pass_list", []),
                        ("jsdelivr", 0)):
        monkeypatch.setattr(core, name, value)


# 性质：S1-07 上游 `Location` 指向站外时跟随一次
def test_external_location_is_followed_once():
    calls = []

    def mock(request):
        calls.append(str(request.url))
        if len(calls) == 1:
            return upstream(302, b"", {"Location": "https://example.com/thing"})
        return upstream(200, b"followed")

    status, _, content, _ = call("/github.com/octocat/Hello-World/archive/master.zip",
                                 mock=mock)
    assert status == 200
    assert content == b"followed"
    assert calls[0].startswith("https://github.com/octocat/Hello-World/archive/master.zip")
    assert calls[1] == "https://example.com/thing"


# 性质：S1-08 jsdelivr 模式下 blob 改写成 `@` 形态并指向 cdn.jsdelivr.net
def test_jsdelivr_redirects_blob(monkeypatch):
    monkeypatch.setattr(core, "jsdelivr", 1)
    status, headers, _, _ = call("/github.com/octocat/Hello-World/blob/main/a.txt",
                                 mock=lambda request: upstream(200, b"x"))
    assert status == 302
    assert headers["location"] == "https://cdn.jsdelivr.net/gh/octocat/Hello-World@main/a.txt"


# 性质：S1-09 jsdelivr 模式下 raw 指向 cdn.jsdelivr.net 并保留 `@ref`
def test_jsdelivr_redirects_raw(monkeypatch):
    monkeypatch.setattr(core, "jsdelivr", 1)
    status, headers, _, _ = call("/raw.githubusercontent.com/octocat/Hello-World/main/a.txt",
                                 mock=lambda request: upstream(200, b"x"))
    assert status == 302
    location = headers["location"]
    assert location.startswith("https://cdn.jsdelivr.net/gh/octocat/Hello-World@")
    assert location.endswith("/a.txt")


# 性质：S1-10 上游 `Content-Length` 超过大小上限时 302 到上游
def test_size_limit_redirects_to_upstream(monkeypatch):
    monkeypatch.setattr(core, "size_limit", 2)

    status, headers, _, _ = call(
        "/github.com/octocat/Hello-World/archive/master.zip",
        mock=lambda request: upstream(200, b"abc", {"Content-Length": "3"}))
    assert status == 302
    assert headers["location"] == "https://github.com/octocat/Hello-World/archive/master.zip"


@pytest.mark.parametrize("status,body", [(404, b"Not Found"), (403, b"Forbidden"), (500, b"oops")])
# 性质：S1-11 上游 4xx/5xx 的状态、body、头原样给客户端，不猜状态码
def test_upstream_http_error_is_passed_through(status, body):
    def mock(request):
        return upstream(status, body, {"X-From": "upstream"})

    got_status, headers, content, _ = call("/github.com/octocat/Hello-World/archive/master.zip",
                                           mock=mock)
    assert got_status == status
    assert content == body
    assert headers.get("x-from") == "upstream"


# 性质：S1-20 回源请求不补客户端库的默认头（requests / httpx）
def test_asgi_upstream_request_has_no_library_default_headers():
    seen = []

    def mock(request):
        seen.append({k.lower(): v for k, v in request.headers.items()})
        return upstream(200, b"ok")

    asgi.TEST_TRANSPORT = httpx.MockTransport(mock)
    try:
        async def run():
            # 用 httpx.Request 直接构造，不经过 AsyncClient.request（后者会合并默认头）
            request = httpx.Request(
                "GET", "http://proxy/github.com/octocat/Hello-World/archive/master.zip",
                headers={"X-Client-Probe": "probe"})
            async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=asgi.app),
                    base_url="http://proxy") as client:
                return await client.send(request)
        response = asyncio.run(run())
    finally:
        asgi.TEST_TRANSPORT = None

    assert response.status_code == 200
    assert seen, "没有发起回源请求"
    assert set(seen[0]) == {"host", "x-client-probe"}
    assert seen[0]["host"] == "github.com"
    assert seen[0]["x-client-probe"] == "probe"


# 性质：S1-21 `https://` 被折叠成 `https:/` 后仍还原再回源
def test_collapsed_double_slash_is_restored():
    calls = []

    def mock(request):
        calls.append(str(request.url))
        return upstream(200, b"ok")

    status, _, _, _ = call("/https:/github.com/octocat/Hello-World/archive/master.zip",
                           mock=mock)
    assert status == 200
    assert calls == ["https://github.com/octocat/Hello-World/archive/master.zip"]


# 性质：S1-22 响应体按块转发，不整体缓冲
def test_response_body_is_streamed_not_buffered():
    holder = {}

    class Gated(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"first"
            await holder["gate"].wait()
            yield b"second"

        async def aclose(self):
            pass

    def mock(request):
        return httpx.Response(200, headers={"Content-Length": "11"}, stream=Gated())

    async def run():
        holder["gate"] = asyncio.Event()
        holder["first"] = asyncio.Event()
        asgi.TEST_TRANSPORT = httpx.MockTransport(mock)
        path = "/github.com/octocat/Hello-World/archive/master.zip"
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": "GET", "path": path, "raw_path": path.encode(),
            "query_string": b"",
            "headers": [(b"host", b"proxy"), (b"x-client-probe", b"x")],
            "scheme": "http", "server": ("proxy", 80),
            "client": ("127.0.0.1", 123), "root_path": "",
        }
        messages = []
        received = {"body": False}

        async def receive():
            if not received["body"]:
                received["body"] = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await asyncio.Event().wait()

        async def send(message):
            messages.append(message)
            if message["type"] == "http.response.body" and message.get("body"):
                holder["first"].set()

        task = asyncio.create_task(asgi.app(scope, receive, send))
        try:
            await asyncio.wait_for(holder["first"].wait(), timeout=2)
            holder["gate"].set()
            await asyncio.wait_for(task, timeout=5)
        finally:
            asgi.TEST_TRANSPORT = None
        return messages

    messages = asyncio.run(run())
    body = b"".join(m.get("body", b"") for m in messages
                    if m["type"] == "http.response.body")
    assert body == b"firstsecond"


GOOD_PATHS = (
    "/github.com/octocat/Hello-World/archive/master.zip",
    "/github.com/octocat/Hello-World/releases/download/v1/a.zip",
    "/github.com/octocat/Hello-World/blob/main/a.txt",
    "/github.com/octocat/Hello-World/raw/main/a.txt",
    "/github.com/octocat/Hello-World/info/refs?service=git-upload-pack",
    "/github.com/octocat/Hello-World/git-upload-pack",
    "/raw.githubusercontent.com/octocat/Hello-World/main/a.txt",
    "/gist.githubusercontent.com/octocat/abc/raw/a.py",
)


@pytest.mark.parametrize("path", GOOD_PATHS)
# 性质：S2-01 只接受 GitHub 的五类已知路径形态，author/repo 解析正确
def test_asgi_accepts_github_paths(path):
    status, _, _, _ = call(path, mock=lambda request: upstream(200, b"ok"))
    assert status in (200, 302)


BAD_PATHS = (
    "/example.com/a/b/archive/master.zip",
    "/github.com/only-author",
    "/github.com/octocat/Hello-World",
    "/gitlab.com/octocat/Hello-World/archive/master.zip",
)


@pytest.mark.parametrize("path", BAD_PATHS)
# 性质：S2-02 站外域、缺 repo、纯 host 一律不匹配
def test_asgi_rejects_unknown_shapes(path):
    status, _, _, captured = call(path, mock=lambda request: upstream(200, b"ok"))
    assert status == 403
    assert captured == []


# 性质：S2-04 黑名单精确命中返回 403 且不进代理
def test_black_list_blocks_repo(monkeypatch):
    monkeypatch.setattr(core, "black_list", [("octocat", "Hello-World")])
    status, _, content, captured = call(
        "/github.com/octocat/Hello-World/archive/master.zip",
        mock=lambda request: upstream(200, b"ok"))
    assert status == 403
    assert b"Forbidden by black list." in content
    assert captured == []


# 性质：S2-05 黑名单支持 `*/repo` 通配命中
def test_black_list_supports_wildcard_repo(monkeypatch):
    monkeypatch.setattr(core, "black_list", [("*", "Hello-World")])
    status, _, _, _ = call("/github.com/anyone/Hello-World/archive/master.zip",
                           mock=lambda request: upstream(200, b"ok"))
    assert status == 403


# 性质：S2-06 白名单未命中返回 403
def test_white_list_blocks_unlisted_repo(monkeypatch):
    monkeypatch.setattr(core, "white_list", [("someoneelse", "repo")])
    status, _, content, _ = call("/github.com/octocat/Hello-World/archive/master.zip",
                                 mock=lambda request: upstream(200, b"ok"))
    assert status == 403
    assert b"Forbidden by white list." in content


# 性质：S2-07 pass_list 命中只做 302，不发起上游请求
def test_pass_list_redirects_instead_of_proxying(monkeypatch):
    monkeypatch.setattr(core, "pass_list", [("octocat", "Hello-World")])
    status, headers, _, captured = call(
        "/github.com/octocat/Hello-World/archive/master.zip?token=t",
        mock=lambda request: upstream(200, b"ok"))
    assert status == 302
    assert headers["location"] == "https://github.com/octocat/Hello-World/archive/master.zip?token=t"
    assert captured == []


# 性质：S2-08 回源不传 `verify=False`，证书校验保持开启
def test_asgi_tls_verification_is_not_disabled(monkeypatch):
    captured = {}

    class FakeClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(asgi, "_client_cache", {})
    monkeypatch.setattr(asgi.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(asgi, "TEST_TRANSPORT", None)
    async def make():
        return asgi._client()

    asyncio.run(make())
    assert captured, "没有构造回源客户端"
    assert captured.get("verify") is not False
