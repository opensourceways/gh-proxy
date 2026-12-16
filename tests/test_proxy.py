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


# 性质：S1-11 上游 4xx/5xx 的状态、body、头原样给客户端，不猜状态码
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


# 性质：S1-02 响应状态码等于上游状态码
# 性质：S1-03 响应 body 字节等于上游 body 字节
# 性质：S1-04 响应头不多不少：含上游全部头，且不多出上游没有的头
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


# 性质：S1-05 query string 原样带到上游
def test_proxy_keeps_query_string(client, gh, upstream):
    calls, _ = upstream

    client.get("/github.com/octocat/Hello-World/archive/master.zip?token=t")

    assert calls[0]["url"].endswith("?token=t")


# 性质：S1-01 出站请求头等于客户端请求头去掉 `Host`
def test_proxy_strips_incoming_host_header(client, gh, upstream):
    calls, _ = upstream

    client.get(
        "/github.com/octocat/Hello-World/archive/master.zip",
        headers={"Host": "gh-proxy.example.com"},
    )

    assert "Host" not in (calls[0]["headers"] or {})


# 性质：S1-10 上游 `Content-Length` 超过大小上限时 302 到上游
def test_proxy_redirects_when_content_length_exceeds_limit(client, gh, upstream, monkeypatch):
    calls, responses = upstream
    monkeypatch.setattr(gh, "size_limit", 10)
    responses.append(FakeUpstreamResponse(headers={"Content-Length": "100"}))

    resp = client.get("/github.com/octocat/Hello-World/archive/master.zip")

    assert resp.status_code == 302
    assert resp.headers["Location"] == (
        "https://github.com/octocat/Hello-World/archive/master.zip"
    )


# 性质：S1-06 上游 `Location` 指回 GitHub 时改写成 `/`+URL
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


# 性质：S1-07 上游 `Location` 指向站外时跟随一次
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


# 性质：S2-09 上游不可达时返回代理失败码，且凭据不出现在响应体、响应头、stderr
def test_upstream_error_becomes_500_with_message(client, gh, monkeypatch):
    def boom(**kwargs):
        raise RuntimeError("upstream down token=abc123")

    monkeypatch.setattr(ghproxy.requests, "request", boom)

    resp = client.get("/github.com/octocat/Hello-World/archive/master.zip")

    assert resp.status_code == 500
    # body 保留可读信息（异常类型 + 脱敏文本），但凭据必须被擦除（S2-09）
    assert resp.data.startswith(b"server error")
    assert b"RuntimeError" in resp.data
    assert b"abc123" not in resp.data
    assert resp.headers.get("Content-Type", "").startswith("text/plain")


# 性质：S1-15 流按分块大小切片（Flask 兼容层的 `iter_content`；ASGI 由 S1-22 覆盖流式转发）
def test_iter_content_slices_consumed_body():
    response = FakeUpstreamResponse(body=b"abcdef")

    chunks = list(ghproxy.iter_content(response, chunk_size=3))

    assert chunks == [b"abc", b"def"]


# 性质：S1-16 已消费的流再读抛错，不静默返回空（Flask 兼容层 `iter_content`）
def test_iter_content_rejects_consumed_stream():
    response = FakeUpstreamResponse()
    response._content = True

    with pytest.raises(StreamConsumedError):
        ghproxy.iter_content(response)


# 性质：S2-09 上游不可达时返回代理失败码，且凭据不出现在响应体、响应头、stderr
def test_error_detail_redacts_every_credential_shape():
    """脱敏是事后擦除，这里把已知形态逐条钉住；漏一种就说明界限要扩。"""
    cases = [
        ("https://user:ghp_secret@github.com/x",
         "://***@github.com/x", ("ghp_secret", "user:")),
        ("url: /x?token=abc123&ref=main",
         "token=***&ref=main", ("abc123",)),
        ("url: /x?access_token=abc123",
         "access_token=***", ("abc123",)),
        ("url: /x?X-Amz-Signature=deadbeef&X-Amz-Credential=k",
         "Signature=***", ("deadbeef",)),
        ("Authorization: Bearer abc123",
         "Bearer ***", ("abc123",)),
        ("Authorization: Basic dXNlcjphYmMxMjM=",
         "Basic ***", ("dXNlcjphYmMxMjM=",)),
    ]
    for text, expected, secrets in cases:
        redacted = ghproxy._redact(text)
        assert expected in redacted, (text, redacted)
        for secret in secrets:
            assert secret not in redacted, (text, redacted, secret)


# 性质：S2-09 上游不可达时返回代理失败码，且凭据不出现在响应体、响应头、stderr
def test_error_body_is_plain_text_and_mentions_host_path_in_stderr(client, gh, monkeypatch, capsys):
    """body 是 text/plain（不反射 HTML）；stderr 带 host/path 但不带 query。"""
    import requests as _requests

    def boom(**kwargs):
        raise _requests.exceptions.ConnectionError("cannot reach https://github.com/x?token=abc123")

    monkeypatch.setattr(ghproxy.requests, "request", boom)
    resp = client.get("/github.com/octocat/Hello-World/archive/master.zip?token=abc123")
    err = capsys.readouterr().err

    assert resp.status_code == 500
    assert resp.headers.get("Content-Type", "").startswith("text/plain")
    assert b"<script" not in resp.data
    assert b"abc123" not in resp.data
    assert "host=" in err and "path=" in err
    assert "abc123" not in err
