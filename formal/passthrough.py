# -*- coding: utf-8 -*-
"""A1 透传族：9 状态码 × 64 头子集 × 5 种 body = 2880 组合。

性质（规约 `doc/specs.md` 的 P-04.1 / P-04.2 / P-09.1 / P-09.2）：

- P-04.1 出站请求头等于客户端请求头去掉 `Host`
- P-04.2 响应状态码等于上游状态码
- P-09.1 响应 body 字节等于上游 body 字节
- P-09.2 响应头包含上游全部头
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
}
BODIES = (0, 1, 8, 4096, 65536)
CLIENT_HEADERS = {
    "X-Client-Probe": "formal-check",
    "Accept": "*/*",
    "User-Agent": "formal-check/1",
    "Accept-Encoding": "identity",
}
PATH = "/github.com/octocat/Hello-World/archive/master.zip"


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
                yield status, dict(headers), b"x" * size


def run(harness, result, started, deadline):
    harness.patch(harness.fake_upstream)
    for status, headers, body in combos():
        if not result.tick(started, deadline):
            return
        harness.queue.append(FakeUpstream(status, headers, body))
        resp = harness.get(PATH, headers=CLIENT_HEADERS,
                           allow_redirects=False, timeout=10, stream=True)
        sent = {k.lower(): v for k, v in (harness.calls[-1]["headers"] or {}).items()}
        combo = describe(status, headers, body)

        problems = []
        if "host" in sent:
            problems.append("出站头里带了 Host")
        for name, value in CLIENT_HEADERS.items():
            if sent.get(name.lower()) != value:
                problems.append(f"出站头缺 {name}（客户端发 {short(value)}，"
                                f"出站 {short(sent.get(name.lower()))}）")
        if problems:
            result.violate("P-04.1", f"{combo} → " + "；".join(problems))

        if resp.status_code != status:
            result.violate("P-04.2", f"{combo} → 客户端拿到 {resp.status_code}")

        if resp.content != body:
            result.violate("P-09.1",
                           f"{combo} → 客户端拿到 {len(resp.content)}B，"
                           f"前 16 字节 {resp.content[:16]!r}")

        missing = [f"{name}（上游 {short(value)}，客户端 {short(resp.headers.get(name))}）"
                   for name, value in headers.items() if resp.headers.get(name) != value]
        if missing:
            result.violate("P-09.2", f"{combo} → " + "；".join(missing))
        resp.close()
