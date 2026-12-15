# -*- coding: utf-8 -*-
"""S1 透传族的**有界穷举测试**（不是形式化验证）。

矩阵：9 状态码 × 128 上游头子集 × 5 种 body 长度 = 5760 组合，
另加 6 个客户端变体（出站头在拿到上游响应之前就定了，矩阵对它没有多样性）。

只在枚举到的点上给结论；枚举之外（chunked、并发、真实上游）没有结论，
那部分由 `formal/` 的 Z3 证明与 TLA+ 模型检测承担。
"""

# Third Party Libraries
import pytest

# Local Modules
from matrix_support import FakeUpstream, Harness, describe, short

STATUSES = (200, 206, 301, 302, 401, 403, 404, 500, 502)
OPTIONAL_HEADERS = {
    "Content-Type": "text/plain; charset=utf-8",
    "Set-Cookie": "big=" + "x" * 4000,
    "X-From": "upstream",
    "ETag": '"abc123"',
    "Cache-Control": "no-cache",
    "WWW-Authenticate": 'Basic realm="GitHub"',
    "Content-Encoding": "gzip",
}
BODIES = (0, 1, 8, 4096, 65536)
CLIENT_HEADERS = {
    "X-Client-Probe": "matrix",
    "Accept": "*/*",
    "User-Agent": "matrix/1",
    "Accept-Encoding": "identity",
}
PATH = "/github.com/octocat/Hello-World/archive/master.zip"

# 框架自己加的响应头：WSGI 服务器与测试客户端加的，不算「多出来的上游头」
FRAMEWORK_HEADERS = {"server", "date", "connection"}

# 代理自己加的响应头：after_request 回显请求 id（X-Request-Id），不算「多出来的上游头」
PROXY_HEADERS = {"x-request-id"}

# S1-01 的客户端变体：方法、路径、客户端头集合各不同
CLIENT_VARIANTS = (
    ("GET", PATH, dict(CLIENT_HEADERS)),
    ("GET", PATH, {**CLIENT_HEADERS, "Authorization": "Bearer abc123"}),
    ("GET", PATH, {**CLIENT_HEADERS, "Range": "bytes=0-3"}),
    ("GET", PATH, {**CLIENT_HEADERS, "If-None-Match": '"abc123"'}),
    ("GET", PATH, {**CLIENT_HEADERS, "host": "gh-proxy.example"}),
    ("POST", "/github.com/octocat/Hello-World.git/git-upload-pack",
     {**CLIENT_HEADERS, "Content-Type": "application/x-git-upload-pack-request"}),
)

# body 用确定性二进制：含 NUL、CRLF 与非法 UTF-8，能抓到重排、编码损坏、误解压
_BODY_SEED = b"\x00\r\n\xff\xfe\x80abc\x01"


def body_of(size):
    if size == 0:
        return b""
    return (_BODY_SEED * (size // len(_BODY_SEED) + 1))[:size]


def _combos():
    names = list(OPTIONAL_HEADERS)
    for status in STATUSES:
        for mask in range(1 << len(names)):
            headers = {name: OPTIONAL_HEADERS[name]
                       for index, name in enumerate(names) if mask >> index & 1}
            for size in BODIES:
                headers["Content-Length"] = str(size)
                yield status, dict(headers), body_of(size)


def _check_outbound(problems, sent, client_headers, where):
    if "host" in sent:
        problems["S1-01"].append(f"{where} → 出站头里带了 Host")
    for name, value in client_headers.items():
        if name.lower() == "host":
            continue
        if sent.get(name.lower()) != value:
            problems["S1-01"].append(
                f"{where} → 出站头缺 {name}（客户端发 {short(value)}，"
                f"出站 {short(sent.get(name.lower()))}）")


def _check_response_headers(problems, resp, upstream_headers, combo):
    for name, value in upstream_headers.items():
        if resp.headers.get(name) != value:
            problems["S1-04"].append(
                f"{combo} → {name}（上游 {short(value)}，客户端 {short(resp.headers.get(name))}）")
    upstream_lower = {name.lower() for name in upstream_headers}
    for name, value in resp.headers.items():
        lower = name.lower()
        if lower in upstream_lower or lower in FRAMEWORK_HEADERS or lower in PROXY_HEADERS:
            continue
        if lower == "content-type" and "content-type" not in upstream_lower:
            continue  # 上游没给 Content-Type 时 Flask 补一个默认值
        problems["S1-04"].append(f"{combo} → 多出上游没有的头 {name}={short(value)}")


def run_matrix():
    """跑一次完整矩阵，返回 {性质: [问题, ...]}。"""
    problems = {name: [] for name in ("S1-01", "S1-02", "S1-03", "S1-04")}
    with Harness() as harness:
        harness.patch(harness.fake_upstream)

        for method, path, client_headers in CLIENT_VARIANTS:
            harness.queue.append(FakeUpstream(200, {"Content-Length": "0"}, b""))
            harness.request(method, path, headers=client_headers,
                            allow_redirects=False, timeout=10, stream=True).close()
            sent = {k.lower(): v for k, v in (harness.calls[-1]["headers"] or {}).items()}
            _check_outbound(problems, sent, client_headers,
                            f"variant {method} {path} headers={sorted(client_headers)}")

        for status, headers, body in _combos():
            harness.queue.append(FakeUpstream(status, headers, body))
            resp = harness.get(PATH, headers=CLIENT_HEADERS,
                               allow_redirects=False, timeout=10, stream=True)
            sent = {k.lower(): v for k, v in (harness.calls[-1]["headers"] or {}).items()}
            combo = describe(status, headers, body)

            _check_outbound(problems, sent, CLIENT_HEADERS, combo)

            if resp.status_code != status:
                problems["S1-02"].append(f"{combo} → 客户端拿到 {resp.status_code}")

            # 比原始字节：客户端库会按 Content-Encoding 透明解压，resp.content 不是代理发出的字节
            raw = resp.raw.read(decode_content=False)
            if raw != body:
                problems["S1-03"].append(
                    f"{combo} → 客户端拿到 {len(raw)}B，前 16 字节 {raw[:16]!r}")

            _check_response_headers(problems, resp, headers, combo)
            resp.close()
    return problems


@pytest.fixture(scope="module")
def violations():
    """整个模块只跑一次矩阵（5760 + 6 组合）。"""
    return run_matrix()


# 性质：S1-01 出站请求头等于客户端请求头去掉 `Host`
def test_outbound_headers_are_client_headers_minus_host(violations):
    assert not violations["S1-01"], (
        f"{len(violations['S1-01'])} 个组合违反；首个：{violations['S1-01'][0]}")


# 性质：S1-02 响应状态码等于上游状态码
def test_response_status_equals_upstream(violations):
    assert not violations["S1-02"], (
        f"{len(violations['S1-02'])} 个组合违反；首个：{violations['S1-02'][0]}")


# 性质：S1-03 响应 body 字节等于上游 body 字节
def test_response_body_bytes_equal_upstream(violations):
    assert not violations["S1-03"], (
        f"{len(violations['S1-03'])} 个组合违反；首个：{violations['S1-03'][0]}")


# 性质：S1-04 响应头包含上游全部头
def test_response_headers_include_all_upstream_headers(violations):
    assert not violations["S1-04"], (
        f"{len(violations['S1-04'])} 个组合违反；首个：{violations['S1-04'][0]}")
