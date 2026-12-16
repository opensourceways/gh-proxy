# -*- coding: utf-8 -*-
"""功能等价：重写（Flask → ASGI）之后必须原样保住的两条行为。

两条都走入口层（conftest 的 `client` 自起服务），上游由假响应顶替，不联网。
"""

# Third Party Libraries
import requests

from app import main as ghproxy
from matrix_support import FakeSession


class _FakeUpstreamResponse:
    """够 proxy() 用的最小假响应：走 consumed body 分支，不触网。"""

    def __init__(self, body=b"ok", status=200, headers=None):
        self._content = body
        self._content_consumed = True
        self.status_code = status
        self.headers = requests.structures.CaseInsensitiveDict(headers or {})
        self.raw = None


def _capture_prepared_headers(monkeypatch):
    """用 requests 自己的 prepare_request 合并头，抓「requests 层最终发给上游的头」。

    只看 `kwargs["headers"]` 看不到客户端库在 prepare 阶段补的默认头，
    所以必须走一遍真实的 prepare。`trust_env=False` 是为了不把本机
    netrc / 环境变量代理带进断言里——那是测试环境的副作用，不是应用行为。
    """
    captured = []

    def fake_request(method=None, url=None, **kwargs):
        session = requests.Session()
        session.trust_env = False
        prepared = session.prepare_request(
            requests.Request(
                method=method,
                url=url,
                headers=kwargs.get("headers"),
                data=kwargs.get("data"),
            )
        )
        captured.append({"url": url, "headers": dict(prepared.headers)})
        return _FakeUpstreamResponse()

    monkeypatch.setattr(ghproxy, "_new_session", lambda: FakeSession(fake_request))
    return captured


# 性质：S1-20 回源请求不补 requests 默认头
def test_requests_default_headers_are_not_injected_into_upstream(client, gh, monkeypatch):
    """代理不能给上游补 requests 的默认头。

    `app/main.py` 把 `requests.sessions.default_headers` 换成了空映射，
    所以 `Accept: */*` 这类 requests 默认头不该出现在回源请求里；
    客户端自己带来的头必须原样保留。
    """
    captured = _capture_prepared_headers(monkeypatch)

    client.get(
        "/https://github.com/octocat/Hello-World/archive/master.zip",
        headers={"X-Client-Marker": "keep-me"},
    )

    sent = captured[0]["headers"]
    assert sent.get("X-Client-Marker") == "keep-me"
    # requests 的默认头里只有 `Accept: */*` 不会被传输层（urllib3）自动补上，
    # 所以它是「requests 层默认头有没有被清掉」的唯一可靠探针。
    assert "Accept" not in sent, f"requests 默认头被注入回源请求：{sent}"


# 性质：S1-21 `https://` 被折叠成 `https:/` 后仍还原再回源
def test_collapsed_double_slash_is_restored_before_upstream(client, gh, monkeypatch):
    """上游服务器把 `https://` 折叠成 `https:/` 之后，代理必须还原再回源。

    不还原时回源地址变成 `https:/github.com/...`，请求打到 GitHub 根路径，
    客户端拿到 404，看起来像仓库不存在而不是代理坏了。
    """
    calls = []

    def fake_request(method=None, url=None, **kwargs):
        calls.append(url)
        return _FakeUpstreamResponse()

    monkeypatch.setattr(ghproxy, "_new_session", lambda: FakeSession(fake_request))

    resp = client.get("/https:/github.com/octocat/Hello-World/archive/master.zip")

    assert resp.status_code == 200
    assert calls == ["https://github.com/octocat/Hello-World/archive/master.zip"]
