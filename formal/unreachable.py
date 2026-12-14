# -*- coding: utf-8 -*-
"""上游不可达族：2 种失败形态 × 3 条路径 × 2 种 query token × 3 种凭据形态 = 36 组合。

性质 S2-09（规约 `doc/specs.md`）：

1. 状态码 ∈ {500, 502}——代理自己产生的失败码，不是 2xx，也不是任何上游状态码；
2. 客户端带来的凭据不出现在响应 body、任何响应头、以及 stderr 里。

凭据形态：query 里的 token、`Authorization: Bearer`、
`Authorization: Basic`（README 文档化的 `https://user:TOKEN@ghproxy.com/...` 用法会变成
到代理的 Basic 认证头）。

异常用真实 `requests` 打本地不可达 / 静默端点取得，类型与文本都不造假。
"""

# Standard Library
import base64
import contextlib
import io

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

_BASIC = base64.b64encode(b"user:abc123").decode()
# (名称, Authorization 头值或 None, 这条形态带来的敏感串)
AUTH_FORMS = (
    ("none", None, ()),
    ("bearer", "Bearer abc123", (TOKEN_VALUE,)),
    ("basic", f"Basic {_BASIC}", (TOKEN_VALUE, _BASIC)),
)


def run(harness, result, started, deadline):
    for kind in FAILURE_KINDS:
        for path in FAILURE_PATHS:
            for with_token in (False, True):
                for auth_name, auth_value, auth_secrets in AUTH_FORMS:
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

                    headers = dict(CLIENT_HEADERS)
                    if auth_value:
                        headers["Authorization"] = auth_value

                    harness.patch(harness.raiser(failure))
                    stderr = io.StringIO()
                    with contextlib.redirect_stderr(stderr):
                        resp = harness.get(query, headers=headers,
                                           allow_redirects=False, timeout=10)
                    combo = (f"{kind} path={path} token={with_token} auth={auth_name}")

                    secrets = set(auth_secrets)
                    if with_token:
                        secrets.add(TOKEN_VALUE)

                    problems = []
                    if resp.status_code not in (500, 502):
                        problems.append(
                            f"状态码 {resp.status_code} 不是代理失败码 {{500,502}}")
                    body_text = resp.text
                    header_text = "\n".join(f"{k}: {v}" for k, v in resp.headers.items())
                    stderr_text = stderr.getvalue()
                    for secret in sorted(secrets):
                        if secret in body_text:
                            problems.append(f"body 回显了凭据：{short(body_text, 80)}")
                        if secret in header_text:
                            problems.append(f"响应头带出了凭据：{short(header_text, 80)}")
                        if secret in stderr_text:
                            problems.append(f"stderr 带出了凭据：{short(stderr_text, 80)}")
                    if problems:
                        result.violate("S2-09", f"{combo} → " + "；".join(problems))
                    harness.patch(harness.fake_upstream)
