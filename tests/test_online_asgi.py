# -*- coding: utf-8 -*-
"""ASGI 生产入口的在线层：自起服务 + **真实上游**（github.com）。

默认不跑；手动：
    pytest tests/test_online_asgi.py -q
"""

# Standard Library
import asyncio

# Third Party Libraries
import httpx
import pytest

# Local Modules
from app import asgi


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
