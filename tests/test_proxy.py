# -*- coding: utf-8 -*-
"""代理层：透传、头处理、大小限制、Location 重写与异常兜底。"""

# Third Party Libraries
import pytest
from requests.exceptions import StreamConsumedError


class FakeUpstreamResponse:
    """模拟 requests 的流式响应：consumed body 走 iter_slices，不触网。"""

    def __init__(self, body=b"hello", status=200, headers=None):
        import requests as _requests

        self._content = body
        self._content_consumed = True
        self.status_code = status
        self.headers = _requests.structures.CaseInsensitiveDict(headers or {})
        self.raw = None

from app import main as ghproxy


@pytest.fixture
def upstream(monkeypatch):
    """记录每次 requests.request，按队列返回预设响应。"""
    calls = []
    responses = []

    def fake_request(method=None, url=None, **kwargs):
        calls.append({"method": method, "url": url, "headers": kwargs.get("headers")})
        return responses.pop(0) if responses else FakeUpstreamResponse()

    monkeypatch.setattr(ghproxy.requests, "request", fake_request)
    return calls, responses


# 意图：09
@pytest.mark.parametrize("status,body", [(404, b"Not Found"), (401, b"Repository not found."), (403, b"Forbidden")])
def test_upstream_http_error_is_passed_through(client, gh, upstream, status, body):
    """上游的 404/401/403 必须原样透传：状态、body、Set-Cookie、Content-Type 都不许改。

    401 是 git 智能 HTTP 对“仓库不存在”的正常回答（防枚举），代理不能把它改成 404。
    """
    _, responses = upstream
    responses.append(
        FakeUpstreamResponse(
            body=body,
            status=status,
            headers={"Set-Cookie": "big=" + "x" * 4000, "Content-Type": "text/plain; charset=utf-8"},
        )
    )

    resp = client.get("/github.com/octocat/Hello-World/archive/master.zip")

    assert resp.status_code == status
    assert resp.data == body
    assert resp.headers["Set-Cookie"].startswith("big=")
    assert resp.headers["Content-Type"].startswith("text/plain")


# 意图：04
def test_proxy_passes_through_body_status_and_headers(client, gh, upstream):
    calls, responses = upstream
    responses.append(
        FakeUpstreamResponse(body=b"payload", status=206, headers={"X-From": "upstream"})
    )

    resp = client.get("/github.com/octocat/Hello-World/archive/master.zip")

    assert resp.status_code == 206
    assert resp.data == b"payload"
    assert resp.headers["X-From"] == "upstream"
    assert calls[0]["url"] == "https://github.com/octocat/Hello-World/archive/master.zip"


# 意图：05
def test_proxy_keeps_query_string(client, gh, upstream):
    calls, _ = upstream

    client.get("/github.com/octocat/Hello-World/archive/master.zip?token=t")

    assert calls[0]["url"].endswith("?token=t")


# 意图：04
def test_proxy_strips_incoming_host_header(client, gh, upstream):
    calls, _ = upstream

    client.get(
        "/github.com/octocat/Hello-World/archive/master.zip",
        headers={"Host": "gh-proxy.example.com"},
    )

    assert "Host" not in (calls[0]["headers"] or {})


# 意图：08
def test_proxy_redirects_when_content_length_exceeds_limit(client, gh, upstream, monkeypatch):
    calls, responses = upstream
    monkeypatch.setattr(gh, "size_limit", 10)
    responses.append(FakeUpstreamResponse(headers={"Content-Length": "100"}))

    resp = client.get("/github.com/octocat/Hello-World/archive/master.zip")

    assert resp.status_code == 302
    assert resp.headers["Location"] == (
        "https://github.com/octocat/Hello-World/archive/master.zip"
    )


# 意图：06
def test_internal_location_is_rewritten_to_relative_proxy_path(client, gh, upstream):
    calls, responses = upstream
    responses.append(
        FakeUpstreamResponse(
            status=302,
            headers={"Location": "https://github.com/octocat/Hello-World/releases/download/v1/a.zip"},
        )
    )

    resp = client.get("/github.com/octocat/Hello-World/archive/master.zip")

    assert resp.status_code == 302
    assert resp.headers["Location"] == (
        "/https://github.com/octocat/Hello-World/releases/download/v1/a.zip"
    )


# 意图：06
def test_external_location_is_followed_once(client, gh, upstream):
    calls, responses = upstream
    responses.append(
        FakeUpstreamResponse(status=302, headers={"Location": "https://example.com/asset.zip"})
    )
    responses.append(FakeUpstreamResponse(body=b"final"))

    resp = client.get("/github.com/octocat/Hello-World/archive/master.zip")

    assert resp.data == b"final"
    assert [call["url"] for call in calls] == [
        "https://github.com/octocat/Hello-World/archive/master.zip",
        "https://example.com/asset.zip",
    ]


# 意图：12
def test_upstream_error_becomes_500_with_message(client, gh, monkeypatch):
    def boom(**kwargs):
        raise RuntimeError("upstream down token=abc123")

    monkeypatch.setattr(ghproxy.requests, "request", boom)

    resp = client.get("/github.com/octocat/Hello-World/archive/master.zip")

    assert resp.status_code == 500
    assert resp.data == b"server error"
    # 异常文本含上游 URL 的 path/query，回显会把客户端凭据写进响应体（INT-17）
    assert b"token=abc123" not in resp.data
    assert b"upstream down" not in resp.data


# 意图：11
def test_iter_content_slices_consumed_body():
    response = FakeUpstreamResponse(body=b"abcdef")

    chunks = list(ghproxy.iter_content(response, chunk_size=3))

    assert chunks == [b"abc", b"def"]


# 意图：11
def test_iter_content_rejects_consumed_stream():
    response = FakeUpstreamResponse()
    response._content = True

    with pytest.raises(StreamConsumedError):
        ghproxy.iter_content(response)
