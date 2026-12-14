# -*- coding: utf-8 -*-
"""URL 识别：只有 5 类 GitHub 路径能进代理，其余一律拒绝。"""

# Third Party Libraries
import pytest

from app import main as ghproxy


@pytest.mark.parametrize(
    "url, author, repo",
    [
        ("https://github.com/octocat/Hello-World/archive/master.zip", "octocat", "Hello-World"),
        ("github.com/octocat/Hello-World/releases/download/v1/a.zip", "octocat", "Hello-World"),
        ("https://github.com/octocat/Hello-World/blob/main/a.txt", "octocat", "Hello-World"),
        ("https://github.com/octocat/Hello-World/raw/main/a.txt", "octocat", "Hello-World"),
        ("https://github.com/octocat/Hello-World/info/refs?service=git-upload-pack", "octocat", "Hello-World"),
        ("https://github.com/octocat/Hello-World/git-upload-pack", "octocat", "Hello-World"),
        ("https://raw.githubusercontent.com/octocat/Hello-World/main/a.txt", "octocat", "Hello-World"),
        ("https://gist.githubusercontent.com/octocat/abc/raw/a.py", "octocat", None),
    ],
)
# 性质：P-01.1 只接受 GitHub 的五类已知路径形态，author/repo 解析正确
def test_check_url_accepts_github_paths(url, author, repo):
    match = ghproxy.check_url(url)

    assert match is not False
    assert match.group("author") == author
    if repo is not None:
        assert match.group("repo") == repo


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/a/b/archive/master.zip",
        "https://github.com/only-author",
        "https://github.com/octocat/Hello-World",
        "https://gitlab.com/octocat/Hello-World/archive/master.zip",
        "",
    ],
)
# 性质：P-01.2 站外域、缺 repo、纯 host 一律不匹配
def test_check_url_rejects_unknown_shapes(url):
    assert ghproxy.check_url(url) is False
