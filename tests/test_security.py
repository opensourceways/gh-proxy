# -*- coding: utf-8 -*-
"""安全：重写之后必须原样保住的安全属性。

走入口层（conftest 的 `client` 自起服务），上游由假响应顶替，不联网。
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


# 性质：S2-08 回源不传 `verify=False`，证书校验保持开启
def test_upstream_tls_verification_is_not_disabled(client, gh, monkeypatch):
    """回源不能关掉上游证书校验。

    `requests` 不传 `verify` 时默认校验证书；一旦有人为了"快"或为了排障
    顺手加上 `verify=False`，代理就会把中间人替换过的内容当成官方资产转给 CI。
    """
    captured = []

    def fake_request(method=None, url=None, **kwargs):
        captured.append(kwargs)
        return _FakeUpstreamResponse()

    monkeypatch.setattr(ghproxy, "_new_session", lambda: FakeSession(fake_request))

    client.get("/https://github.com/octocat/Hello-World/archive/master.zip")

    assert captured, "代理没有发起回源请求"
    verify = captured[0].get("verify", True)
    assert verify is not False, "回源关掉了上游证书校验"
