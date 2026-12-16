# -*- coding: utf-8 -*-
"""在线层：自起 gh-proxy 本体 + **真实上游**（github.com），不打任何部署实例。

默认不跑：需要外网。CI 用 `-m 'not integration and not online'` 排除；
手动跑：`pytest tests/test_online.py -q`（或 `-m online`）。

与入口层的区别只有一个：不替换 `requests.request`，让代理真的去访问 github.com。
"""

# Standard Library
import asyncio

# Third Party Libraries
import httpx
import pytest

# Local Modules
from app import asgi

# 性质：S1-17 真实上游不存在的仓库在 `info/refs` 上返回 401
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


# 性质：S1-18 真实上游 raw 路径不存在时返回 404
@pytest.mark.online
def test_real_upstream_raw_missing_file_returns_404(client):
    resp = client.get(
        "/https://raw.githubusercontent.com/definitely-not-a-real-org-xyz/"
        "definitely-not-a-repo/main/README.md"
    )

    assert resp.status_code == 404


# 性质：S1-19 真实上游已知 raw 文件原样返回
@pytest.mark.online
def test_real_upstream_serves_known_raw_file(client):
    resp = client.get(
        "/https://raw.githubusercontent.com/octocat/Hello-World/master/README"
    )

    assert resp.status_code == 200
    assert resp.data


def _asgi_get(path):
    """ASGI 版的在线请求：真实上游 github.com，不经过 Flask 的 client fixture。"""
    async def run():
        transport = httpx.ASGITransport(app=asgi.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://proxy") as client:
            return await client.get(path)
    return asyncio.run(run())


# 性质：S1-17 真实上游不存在的仓库在 `info/refs` 上返回 401
@pytest.mark.online
def test_asgi_real_upstream_missing_repo_returns_401():
    resp = _asgi_get(
        "/github.com/definitely-not-a-real-org-xyz/definitely-not-a-repo/info/refs"
        "?service=git-upload-pack"
    )
    assert resp.status_code == 401
    assert resp.content
    assert b"server error" not in resp.content


# 性质：S1-18 真实上游 raw 路径不存在时返回 404
@pytest.mark.online
def test_asgi_real_upstream_raw_missing_file_returns_404():
    resp = _asgi_get(
        "/https://raw.githubusercontent.com/definitely-not-a-real-org-xyz/"
        "definitely-not-a-repo/main/README.md"
    )
    assert resp.status_code == 404


# 性质：S1-19 真实上游已知 raw 文件原样返回
@pytest.mark.online
def test_asgi_real_upstream_serves_known_raw_file():
    resp = _asgi_get("/https://raw.githubusercontent.com/octocat/Hello-World/master/README")
    assert resp.status_code == 200
    assert resp.content
