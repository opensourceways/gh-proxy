# -*- coding: utf-8 -*-
"""S2-09 上游不可达族的**有界穷举测试**（不是形式化验证）。

矩阵：2 种失败形态 × 3 条路径 × 2 种 query token × 3 种凭据形态 = 36 组合。
异常用真实 `requests` 打本地不可达 / 静默端点取得，类型与文本都不造假。

「往后的行为」——上游挂住时 worker 会不会被永久占住——不在这里测，
那是 `formal/tla/GhProxyWorkers.tla` 的活性性质。
"""

# Standard Library
import base64
import contextlib
import io

# Third Party Libraries
import pytest

# Local Modules
from matrix_support import Harness, short

CLIENT_HEADERS = {
    "X-Client-Probe": "matrix",
    "Accept": "*/*",
    "User-Agent": "matrix/1",
    "Accept-Encoding": "identity",
}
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


def run_matrix():
    problems = []
    with Harness() as harness:
        for kind in FAILURE_KINDS:
            for path in FAILURE_PATHS:
                for with_token in (False, True):
                    for auth_name, auth_value, auth_secrets in AUTH_FORMS:
                        query = (path + ("&" if "?" in path else "?") + TOKEN
                                 if with_token else path)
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
                        stdout = io.StringIO()
                        with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(stdout):
                            resp = harness.get(query, headers=headers,
                                               allow_redirects=False, timeout=10)
                        combo = f"{kind} path={path} token={with_token} auth={auth_name}"

                        secrets = set(auth_secrets)
                        if with_token:
                            secrets.add(TOKEN_VALUE)

                        body_text = resp.text
                        header_text = "\n".join(f"{k}: {v}" for k, v in resp.headers.items())
                        stderr_text = stderr.getvalue()
                        stdout_text = stdout.getvalue()
                        if resp.status_code not in (500, 502):
                            problems.append(
                                f"{combo} → 状态码 {resp.status_code} 不是代理失败码 {{500,502}}")
                        for secret in sorted(secrets):
                            if secret in body_text:
                                problems.append(f"{combo} → body 回显凭据：{short(body_text, 80)}")
                            if secret in header_text:
                                problems.append(f"{combo} → 响应头带出凭据：{short(header_text, 80)}")
                            if secret in stderr_text:
                                problems.append(f"{combo} → stderr 带出凭据：{short(stderr_text, 80)}")
                            if secret in stdout_text:
                                problems.append(f"{combo} → stdout 访问日志带出凭据：{short(stdout_text, 80)}")
                        harness.patch(harness.fake_upstream)
    return problems


@pytest.fixture(scope="module")
def violations():
    return run_matrix()


# 性质：S2-09 上游不可达时返回代理失败码，且不回显客户端凭据
def test_unreachable_upstream_yields_proxy_error_without_credentials(violations):
    assert not violations, f"{len(violations)} 个组合违反；首个：{violations[0]}"
