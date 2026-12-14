# -*- coding: utf-8 -*-
"""透传族：9 状态码 × 128 头子集 × 5 种 body = 5760 组合，另加 6 个客户端变体。

性质（规约 `doc/specs.md` 的 S1-01 … S1-04）：

- S1-01 出站请求头等于客户端请求头去掉 `Host`
- S1-02 响应状态码等于上游状态码
- S1-03 响应 body 字节等于上游 body 字节
- S1-04 响应头不多不少：包含上游全部头，且不多出上游没有的头（框架加的除外）

出站头在应用拿到上游响应**之前**就构造好了，所以 2880 组合对 S1-01 没有多样性；
S1-01 的多样性来自客户端变体（方法、路径、客户端头集合）。
"""

# Third Party Libraries
import requests

# Local Modules
from .runtime import describe, short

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
    "X-Client-Probe": "formal-check",
    "Accept": "*/*",
    "User-Agent": "formal-check/1",
    "Accept-Encoding": "identity",
}
PATH = "/github.com/octocat/Hello-World/archive/master.zip"

# 框架自己加的响应头：WSGI 服务器与测试客户端加的，不算「多出来的上游头」
FRAMEWORK_HEADERS = {"server", "date", "connection"}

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


class FakeUpstream:
    """上游替身：状态、头、body 全部由调用方给，body 长度与 Content-Length 一致。"""

    def __init__(self, status, headers, body):
        self._content = body
        self._content_consumed = True
        self.status_code = status
        self.headers = requests.structures.CaseInsensitiveDict(headers)
        self.raw = None


def combos():
    names = list(OPTIONAL_HEADERS)
    for status in STATUSES:
        for mask in range(1 << len(names)):
            headers = {name: OPTIONAL_HEADERS[name]
                       for index, name in enumerate(names) if mask >> index & 1}
            for size in BODIES:
                headers["Content-Length"] = str(size)
                yield status, dict(headers), body_of(size)


def _check_outbound(result, sent, client_headers, combo):
    problems = []
    if "host" in sent:
        problems.append("出站头里带了 Host")
    for name, value in client_headers.items():
        if name.lower() == "host":
            continue
        if sent.get(name.lower()) != value:
            problems.append(f"出站头缺 {name}（客户端发 {short(value)}，"
                            f"出站 {short(sent.get(name.lower()))}）")
    if problems:
        result.violate("S1-01", f"{combo} → " + "；".join(problems))


def _check_response_headers(result, resp, upstream_headers, combo):
    problems = [f"{name}（上游 {short(value)}，客户端 {short(resp.headers.get(name))}）"
                for name, value in upstream_headers.items() if resp.headers.get(name) != value]
    upstream_lower = {name.lower() for name in upstream_headers}
    for name, value in resp.headers.items():
        lower = name.lower()
        if lower in upstream_lower or lower in FRAMEWORK_HEADERS:
            continue
        if lower == "content-type" and "content-type" not in upstream_lower:
            continue  # 上游没给 Content-Type 时 Flask 补一个默认值
        problems.append(f"多出上游没有的头 {name}={short(value)}")
    if problems:
        result.violate("S1-04", f"{combo} → " + "；".join(problems))


def run(harness, result, started, deadline):
    harness.patch(harness.fake_upstream)

    # ---- S1-01 的客户端变体：出站头在拿到上游响应前就定了 ----
    for method, path, client_headers in CLIENT_VARIANTS:
        if not result.tick(started, deadline):
            return
        harness.queue.append(FakeUpstream(200, {"Content-Length": "0"}, b""))
        harness.request(method, path, headers=client_headers,
                        allow_redirects=False, timeout=10, stream=True).close()
        sent = {k.lower(): v for k, v in (harness.calls[-1]["headers"] or {}).items()}
        _check_outbound(result, sent, client_headers,
                        f"variant {method} {path} headers={sorted(client_headers)}")

    # ---- 透传族 2880 组合 ----
    for status, headers, body in combos():
        if not result.tick(started, deadline):
            return
        harness.queue.append(FakeUpstream(status, headers, body))
        resp = harness.get(PATH, headers=CLIENT_HEADERS,
                           allow_redirects=False, timeout=10, stream=True)
        sent = {k.lower(): v for k, v in (harness.calls[-1]["headers"] or {}).items()}
        combo = describe(status, headers, body)

        _check_outbound(result, sent, CLIENT_HEADERS, combo)

        if resp.status_code != status:
            result.violate("S1-02", f"{combo} → 客户端拿到 {resp.status_code}")

        # 比原始字节：客户端库会按 Content-Encoding 透明解压，resp.content 不是代理实际发出的字节
        raw = resp.raw.read(decode_content=False)
        if raw != body:
            result.violate("S1-03",
                           f"{combo} → 客户端拿到 {len(raw)}B，"
                           f"前 16 字节 {raw[:16]!r}")

        _check_response_headers(result, resp, headers, combo)
        resp.close()
