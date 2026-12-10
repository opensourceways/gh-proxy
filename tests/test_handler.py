# -*- coding: utf-8 -*-
"""路由层：拒绝、访问控制、passby、jsDelivr 跳转与首页。"""

# Third Party Libraries
import pytest


# 意图：01
def test_invalid_path_is_rejected(client, gh):
    resp = client.get("/not-a-github-url")

    assert resp.status_code == 403
    assert b"Invalid input." in resp.data


# 意图：02
def test_black_list_blocks_repo(client, gh, monkeypatch):
    monkeypatch.setattr(gh, "black_list", [("octocat", "Hello-World")])

    resp = client.get("/github.com/octocat/Hello-World/archive/master.zip")

    assert resp.status_code == 403
    assert b"Forbidden by black list." in resp.data


# 意图：02
def test_black_list_supports_wildcard_repo(client, gh, monkeypatch):
    monkeypatch.setattr(gh, "black_list", [("*", "Hello-World")])

    resp = client.get("/github.com/anyone/Hello-World/archive/master.zip")

    assert resp.status_code == 403


# 意图：02
def test_white_list_blocks_unlisted_repo(client, gh, monkeypatch):
    monkeypatch.setattr(gh, "white_list", [("someoneelse", "repo")])

    resp = client.get("/github.com/octocat/Hello-World/archive/master.zip")

    assert resp.status_code == 403
    assert b"Forbidden by white list." in resp.data


# 意图：03
def test_pass_list_redirects_instead_of_proxying(client, gh, monkeypatch):
    monkeypatch.setattr(gh, "pass_list", [("octocat", "Hello-World")])

    resp = client.get("/github.com/octocat/Hello-World/archive/master.zip?token=t")

    assert resp.status_code == 302
    assert resp.headers["Location"] == (
        "https://github.com/octocat/Hello-World/archive/master.zip?token=t"
    )


# 意图：07
def test_jsdelivr_redirects_blob_urls(client, gh, monkeypatch):
    monkeypatch.setattr(gh, "jsdelivr", 1)

    resp = client.get("/github.com/octocat/Hello-World/blob/main/a.txt")

    assert resp.status_code == 302
    assert resp.headers["Location"] == (
        "https://cdn.jsdelivr.net/gh/octocat/Hello-World@main/a.txt"
    )


# 意图：07
def test_jsdelivr_redirects_raw_urls(client, gh, monkeypatch):
    monkeypatch.setattr(gh, "jsdelivr", 1)

    resp = client.get("/raw.githubusercontent.com/octocat/Hello-World/main/a.txt")

    assert resp.status_code == 302
    location = resp.headers["Location"]
    assert location.startswith("https://cdn.jsdelivr.net/gh/octocat/Hello-World@")
    assert location.endswith("/a.txt")


# 意图：10
def test_index_redirects_query_to_path(client, gh):
    resp = client.get("/?q=github.com/octocat/Hello-World/archive/master.zip")

    assert resp.status_code == 302
    assert resp.headers["Location"].endswith(
        "/github.com/octocat/Hello-World/archive/master.zip"
    )


# 意图：10
def test_index_serves_landing_page(client, gh):
    resp = client.get("/")

    assert resp.status_code == 200
    assert b"gh-proxy index" in resp.data


# 意图：10
def test_favicon_is_served(client, gh):
    resp = client.get("/favicon.ico")

    assert resp.status_code == 200
    assert resp.headers["Content-Type"] == "image/vnd.microsoft.icon"
    assert resp.data == b"\x00\x01favicon"
