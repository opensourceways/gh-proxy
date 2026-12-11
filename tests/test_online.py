# -*- coding: utf-8 -*-
"""在线层：自起 gh-proxy 本体 + **真实上游**（github.com），不打任何部署实例。

默认不跑：需要外网。CI 用 `-m 'not integration and not online'` 排除；
手动跑：`pytest tests/test_online.py -q`（或 `-m online`）。

与入口层的区别只有一个：不替换 `requests.request`，让代理真的去访问 github.com。
"""

# Standard Library
import time

# Third Party Libraries
import pytest

# 意图：13
@pytest.mark.online
def test_real_upstream_missing_repo_returns_401(client):
    """不存在的仓库，git 智能 HTTP 由 GitHub 返回 401（防枚举），代理不许改成 404。"""
    resp = client.get(
        "/github.com/definitely-not-a-real-org-xyz/definitely-not-a-repo/info/refs"
        "?service=git-upload-pack"
    )

    assert resp.status_code == 401
    # GitHub 的 401 文案随 User-Agent/凭据变化（本地看到的是
    # "Invalid username or token..."，线上部署看到的是 "Repository not found."），
    # 所以断言“是上游文案”而不是某个固定句子：非空且不是代理自己拼的 server error。
    assert resp.data
    assert b"server error" not in resp.data


# 意图：13
@pytest.mark.online
def test_real_upstream_raw_missing_file_returns_404(client):
    resp = client.get(
        "/https://raw.githubusercontent.com/definitely-not-a-real-org-xyz/"
        "definitely-not-a-repo/main/README.md"
    )

    assert resp.status_code == 404


# 意图：13
@pytest.mark.online
def test_real_upstream_serves_known_raw_file(client):
    resp = client.get(
        "/https://raw.githubusercontent.com/octocat/Hello-World/master/README"
    )

    assert resp.status_code == 200
    assert resp.data


# 意图：22
@pytest.mark.online
def test_real_upstream_large_asset_is_streamed_not_buffered(client):
    """大资产必须边收边发：首字节时间应远小于总耗时。

    整体缓冲的实现会等上游全部收完才发第一个字节，首字节时间≈总耗时。
    `_RealResponse` 只暴露 .data/.status_code，流式读取要拿它包着的 requests 响应。
    """
    path = (
        "/github.com/astral-sh/uv/releases/download/0.4.18/"
        "uv-x86_64-unknown-linux-gnu.tar.gz"
    )

    started = time.monotonic()
    resp = client.get(path, stream=True)
    first_byte = time.monotonic() - started

    total = 0
    for chunk in resp._response.iter_content(65536):
        total += len(chunk)
    elapsed = time.monotonic() - started

    assert total > 1_000_000, f"资产太小，测不出流式：{total} 字节"
    assert first_byte < elapsed / 2, (
        f"首字节 {first_byte:.2f}s 接近总耗时 {elapsed:.2f}s，疑似整体缓冲"
    )
