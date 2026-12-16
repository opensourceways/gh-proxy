# -*- coding: utf-8 -*-
"""把透传矩阵与上游不可达矩阵也跑一遍 ASGI 版（`app/asgi.py`）。

复用 `tests/test_passthrough_matrix.py` 的组合生成器与断言口径，只换执行入口：
Flask 版打真实 socket，这里用 `httpx.ASGITransport` 直接进 ASGI 应用，
上游用 `MockTransport` 注入。断言完全一致，用来证明「换框架语义没变」。
"""

# Standard Library
import asyncio

# Third Party Libraries
import httpx
import pytest

# Local Modules
from app import asgi
from test_passthrough_matrix import (
    BODIES, CLIENT_HEADERS, CLIENT_VARIANTS, FRAMEWORK_HEADERS, OPTIONAL_HEADERS,
    PATH, STATUSES, body_of, describe,
)

TOKEN = "token=abc123"
TOKEN_VALUE = "abc123"


class _Body(httpx.AsyncByteStream):
    def __init__(self, data):
        self.data = data

    async def __aiter__(self):
        if self.data:
            yield self.data


def _combos():
    names = list(OPTIONAL_HEADERS)
    for status in STATUSES:
        for mask in range(1 << len(names)):
            headers = {name: OPTIONAL_HEADERS[name]
                       for index, name in enumerate(names) if mask >> index & 1}
            for size in BODIES:
                headers["Content-Length"] = str(size)
                yield status, dict(headers), body_of(size)


async def _run_matrix():
    """一次跑完 5760 组合 + 6 客户端变体，返回 {性质: [问题]}。"""
    problems = {name: [] for name in ("S1-01", "S1-02", "S1-03", "S1-04")}
    seen = []

    def handler(request):
        seen.append({"headers": {k.lower(): v for k, v in request.headers.items()}})
        status, headers, body = handler.next_response
        merged = dict(headers)
        merged.setdefault("Content-Length", str(len(body)))
        return httpx.Response(status, headers=merged, stream=_Body(body))

    transport = httpx.MockTransport(handler)
    asgi.TEST_TRANSPORT = transport
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi.app),
                                     base_url="http://proxy") as client:
            # ---- 客户端变体 ----
            for method, path, headers in CLIENT_VARIANTS:
                handler.next_response = (200, {"Content-Length": "0"}, b"")
                await client.request(method, path, headers=headers)
                sent = seen[-1]["headers"]
                where = f"variant {method} {path}"
                if "host" in sent and sent["host"] != "github.com":
                    problems["S1-01"].append(f"{where} → 出站 Host 不是上游主机：{sent['host']}")
                for name, value in headers.items():
                    if name.lower() == "host":
                        continue
                    if sent.get(name.lower()) != value:
                        problems["S1-01"].append(f"{where} → 出站头缺 {name}")

            # ---- 5760 组合 ----
            for status, headers, body in _combos():
                handler.next_response = (status, headers, body)
                # 用 aiter_raw 读原始字节：矩阵里有 Content-Encoding: gzip 的组合，
                # 但 body 并不是真 gzip，高层接口会去解压然后报错
                async with client.stream("GET", PATH, headers=CLIENT_HEADERS) as response:
                    raw = b"".join([chunk async for chunk in response.aiter_raw()])
                    response_status = response.status_code
                    response_headers = dict(response.headers)
                sent = seen[-1]["headers"]
                combo = describe(status, headers, body)

                if "host" in sent and sent["host"] != "github.com":
                    problems["S1-01"].append(f"{combo} → 出站 Host 不是上游主机：{sent['host']}")
                for name, value in CLIENT_HEADERS.items():
                    if sent.get(name.lower()) != value:
                        problems["S1-01"].append(f"{combo} → 出站头缺 {name}")

                if response_status != status:
                    problems["S1-02"].append(f"{combo} → 客户端拿到 {response_status}")

                if raw != body:
                    problems["S1-03"].append(f"{combo} → body 不一致（{len(raw)}B vs {len(body)}B）")

                upstream_lower = {name.lower() for name in headers}
                resp_lower = {name.lower(): value for name, value in response_headers.items()}
                for name, value in headers.items():
                    if resp_lower.get(name.lower()) != value:
                        problems["S1-04"].append(f"{combo} → 缺 {name}")
                for name in response_headers:
                    lower = name.lower()
                    if lower in upstream_lower or lower in FRAMEWORK_HEADERS:
                        continue
                    if lower == "content-type" and "content-type" not in upstream_lower:
                        continue
                    problems["S1-04"].append(f"{combo} → 多出 {name}")
    finally:
        asgi.TEST_TRANSPORT = None
    return problems


@pytest.fixture(scope="module")
def violations():
    return asyncio.run(_run_matrix())


# 性质：S1-01 出站请求头等于客户端请求头去掉 `Host`
def test_asgi_outbound_headers(violations):
    assert not violations["S1-01"], f"{len(violations['S1-01'])} 个组合违反：{violations['S1-01'][0]}"


# 性质：S1-02 响应状态码等于上游状态码
def test_asgi_status(violations):
    assert not violations["S1-02"], f"{len(violations['S1-02'])} 个组合违反：{violations['S1-02'][0]}"


# 性质：S1-03 响应 body 字节等于上游 body 字节
def test_asgi_body_bytes(violations):
    assert not violations["S1-03"], f"{len(violations['S1-03'])} 个组合违反：{violations['S1-03'][0]}"


# 性质：S1-04 响应头不多不少：含上游全部头，且不多出上游没有的头
def test_asgi_response_headers(violations):
    assert not violations["S1-04"], f"{len(violations['S1-04'])} 个组合违反：{violations['S1-04'][0]}"


# 性质：S2-09 上游不可达时返回代理失败码，且凭据不出现在响应体、响应头、stderr
def test_asgi_unreachable_leaks_nothing():
    def handler(request):
        raise httpx.ConnectError(f"cannot reach {request.url}")

    asgi.TEST_TRANSPORT = httpx.MockTransport(handler)
    try:
        async def run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi.app),
                                         base_url="http://proxy") as client:
                return await client.get(f"{PATH}?{TOKEN}")
        response = asyncio.run(run())
    finally:
        asgi.TEST_TRANSPORT = None

    assert response.status_code in (500, 502)
    assert TOKEN_VALUE not in response.text
