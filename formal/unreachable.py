# -*- coding: utf-8 -*-
"""A2 上游不可达族：2 种失败形态 × 3 条路径 × 2 种 token 形态 = 12 组合。

性质 P-12.1（规约 `doc/specs.md`）：

1. 状态码 ∈ {500, 502}——代理自己产生的失败码，不是 2xx，也不是任何上游状态码；
2. 响应 body 不含客户端 query 里的 token 值。

异常用真实 `requests` 打本地不可达 / 静默端点取得，类型与文本都不造假。
"""

# Local Modules
from .passthrough import CLIENT_HEADERS
from .runtime import short

FAILURE_PATHS = (
    "/github.com/octocat/Hello-World/archive/master.zip",
    "/https://raw.githubusercontent.com/octocat/Hello-World/master/README",
    "/github.com/octocat/Hello-World/info/refs?service=git-upload-pack",
)
FAILURE_KINDS = ("ConnectionError", "ReadTimeout")
TOKEN = "token=abc123"
TOKEN_VALUE = "abc123"


def run(harness, result, started, deadline):
    for kind in FAILURE_KINDS:
        for path in FAILURE_PATHS:
            for with_token in (False, True):
                if not result.tick(started, deadline):
                    return
                query = path + ("&" if "?" in path else "?") + TOKEN if with_token else path
                target = ("http://127.0.0.1:1" if kind == "ConnectionError"
                          else f"http://127.0.0.1:{harness.silent_port}") + query
                try:
                    harness.original_request(
                        "GET", target,
                        timeout=2 if kind == "ConnectionError" else 0.3)
                    raise AssertionError(f"预期 {kind} 但上游调用成功了")
                except Exception as exc:  # 真实异常，类型与文本都不造假
                    failure = exc

                harness.patch(harness.raiser(failure))
                resp = harness.get(query, headers=CLIENT_HEADERS,
                                   allow_redirects=False, timeout=10)
                combo = f"{kind} path={path} token={with_token}"
                body_text = resp.text

                problems = []
                if resp.status_code not in (500, 502):
                    problems.append(f"状态码 {resp.status_code} 不是代理失败码 {{500,502}}")
                if with_token and TOKEN_VALUE in body_text:
                    problems.append(f"body 回显了客户端 token：{short(body_text, 80)}")
                if problems:
                    result.violate("P-12.1", f"{combo} → " + "；".join(problems))
                harness.patch(harness.fake_upstream)
