# -*- coding: utf-8 -*-
"""性能：占用与转发的形状——响应体必须按块走，不能整体读进内存。

走入口层（conftest 的 `client` 自起服务），上游由假响应顶替，不联网。
"""

# Third Party Libraries
import requests

from app import main as ghproxy
from matrix_support import FakeSession


class _LazyRaw:
    """只提供流式读的上游 body：按块产出，并记录产出进度。"""

    def __init__(self, chunks):
        self._chunks = chunks
        self.produced = 0

    def stream(self, chunk_size=None, decode_content=False):
        for chunk in self._chunks:
            self.produced += 1
            yield chunk


class _StreamingOnlyUpstream:
    """整体读取接口（`content` / `text`）一律抛错的上游响应。

    代理只要碰了这两个属性就会拿到异常，被 `proxy()` 的兜底分支转成 500，
    用例据此判定「实现改成了整体缓冲」。
    """

    def __init__(self, chunks):
        self._content = b""
        self._content_consumed = False
        self.status_code = 200
        self.headers = requests.structures.CaseInsensitiveDict(
            {"Content-Type": "application/octet-stream"}
        )
        self.raw = _LazyRaw(chunks)

    @property
    def content(self):
        raise AssertionError("代理整体读取了上游响应体（content）")

    @property
    def text(self):
        raise AssertionError("代理整体读取了上游响应体（text）")


# 性质：S1-22 响应体按块转发，不整体缓冲
def test_response_body_is_streamed_not_buffered(client, gh, monkeypatch):
    """回源响应必须按块读、按块转发，不整体读进内存。

    假上游把 `content` / `text` 换成会抛错的属性：实现一旦改成整体读取，
    入口层就会拿到 500；正常流式转发时状态是 200 且字节完整。
    """
    chunks = [b"x" * 1024] * 512
    expected = b"".join(chunks)

    def fake_request(method=None, url=None, **kwargs):
        return _StreamingOnlyUpstream(chunks)

    monkeypatch.setattr(ghproxy, "_new_session", lambda: FakeSession(fake_request))

    resp = client.get("/https://github.com/octocat/Hello-World/archive/master.zip")

    assert resp.status_code == 200, f"代理没有按块转发：{resp.data[:120]!r}"
    assert resp.data == expected
