# -*- coding: utf-8 -*-
"""路由层：拒绝、访问控制、passby、jsDelivr 跳转与首页。"""

# Third Party Libraries
import pytest


# 性质：P-01.3 不匹配的路径返回 403 `Invalid input.`，不进代理
def test_invalid_path_is_rejected(client, gh):
    resp = client.get("/not-a-github-url")

    assert resp.status_code == 403
    assert b"Invalid input." in resp.data


# 性质：P-02.1 黑名单精确命中返回 403 且不进代理
def test_black_list_blocks_repo(client, gh, monkeypatch):
    monkeypatch.setattr(gh, "black_list", [("octocat", "Hello-World")])

    resp = client.get("/github.com/octocat/Hello-World/archive/master.zip")

    assert resp.status_code == 403
    assert b"Forbidden by black list." in resp.data


# 性质：P-02.2 黑名单支持 `*/repo` 通配命中
def test_black_list_supports_wildcard_repo(client, gh, monkeypatch):
    monkeypatch.setattr(gh, "black_list", [("*", "Hello-World")])

    resp = client.get("/github.com/anyone/Hello-World/archive/master.zip")

    assert resp.status_code == 403


# 性质：P-02.3 白名单未命中返回 403
def test_white_list_blocks_unlisted_repo(client, gh, monkeypatch):
    monkeypatch.setattr(gh, "white_list", [("someoneelse", "repo")])

    resp = client.get("/github.com/octocat/Hello-World/archive/master.zip")

    assert resp.status_code == 403
    assert b"Forbidden by white list." in resp.data


# 性质：P-03.1 pass_list 命中只做 302，不发起上游请求
def test_pass_list_redirects_instead_of_proxying(client, gh, monkeypatch):
    monkeypatch.setattr(gh, "pass_list", [("octocat", "Hello-World")])

    resp = client.get("/github.com/octocat/Hello-World/archive/master.zip?token=t")

    assert resp.status_code == 302
    assert resp.headers["Location"] == (
        "https://github.com/octocat/Hello-World/archive/master.zip?token=t"
    )


# 性质：P-07.1 jsdelivr 模式下 blob 改写成 `@` 形态并指向 cdn.jsdelivr.net
def test_jsdelivr_redirects_blob_urls(client, gh, monkeypatch):
    monkeypatch.setattr(gh, "jsdelivr", 1)

    resp = client.get("/github.com/octocat/Hello-World/blob/main/a.txt")

    assert resp.status_code == 302
    assert resp.headers["Location"] == (
        "https://cdn.jsdelivr.net/gh/octocat/Hello-World@main/a.txt"
    )


# 性质：P-07.2 jsdelivr 模式下 raw 指向 cdn.jsdelivr.net 并保留 `@ref`
def test_jsdelivr_redirects_raw_urls(client, gh, monkeypatch):
    monkeypatch.setattr(gh, "jsdelivr", 1)

    resp = client.get("/raw.githubusercontent.com/octocat/Hello-World/main/a.txt")

    assert resp.status_code == 302
    location = resp.headers["Location"]
    assert location.startswith("https://cdn.jsdelivr.net/gh/octocat/Hello-World@")
    assert location.endswith("/a.txt")


# 性质：P-10.2 `GET /?q=<url>` 302 到 `/<url>`
def test_index_redirects_query_to_path(client, gh):
    resp = client.get("/?q=github.com/octocat/Hello-World/archive/master.zip")

    assert resp.status_code == 302
    assert resp.headers["Location"].endswith(
        "/github.com/octocat/Hello-World/archive/master.zip"
    )


# 性质：P-10.1 `GET /` 返回落地页
def test_index_serves_landing_page(client, gh):
    resp = client.get("/")

    assert resp.status_code == 200
    assert b"gh-proxy index" in resp.data


# 性质：P-10.3 `/favicon.ico` 返回图标
def test_favicon_is_served(client, gh):
    resp = client.get("/favicon.ico")

    assert resp.status_code == 200
    assert resp.headers["Content-Type"] == "image/vnd.microsoft.icon"
    assert resp.data == b"\x00\x01favicon"
