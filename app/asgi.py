# -*- coding: utf-8 -*-
"""gh-proxy 的 ASGI 实现（Starlette + httpx）。

与 Flask 版（`app/main.py`）的关系：

- **语义**复用 `app.main` 里的纯函数与配置（`check_url`、`exp1..exp5`、三张名单、
  `jsdelivr`、`size_limit`），不复制一份判定逻辑；
- **行为**按 `doc/async_refactor_design.md` 的四条目标实现：三层超时里的连接/读超时、
  显式并发上限（超限 503 + Retry-After）、客户端断开即取消上游、流式转发不缓冲。

还没做的（设计 §4.1 后半）：速率下限 / 总时长上限——大 pack 合法地跑很久，
一刀切的总时长会误杀正常 clone，留到量过速率分布再定。

测试缝：`TEST_TRANSPORT` 只给用例注入 httpx.MockTransport 用，生产为 None。
"""

# Standard Library
import asyncio
import os
import sys

# Third Party Libraries
import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response, StreamingResponse
from starlette.routing import Route

# Local Modules
# 仓库里是 app 包（`from app import main`）；容器里 /app 就是包目录，
# 模块名是 main / asgi，所以两种都支持
try:
    from app import main as core
except ImportError:  # pragma: no cover - 只在容器内生效
    import main as core

CONNECT_TIMEOUT = float(os.getenv("GH_PROXY_CONNECT_TIMEOUT", "30"))
READ_TIMEOUT = float(os.getenv("GH_PROXY_READ_TIMEOUT", "300"))
MAX_INFLIGHT = int(os.getenv("GH_PROXY_MAX_INFLIGHT", "2000"))
CHUNK_SIZE = core.CHUNK_SIZE
TIMEOUT = httpx.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT)

# 只被用例替换；生产为 None
TEST_TRANSPORT = None

class _Cap:
    """非阻塞并发计数：检查与自增之间没有 await，事件循环单线程下是原子的。

    不用 asyncio.Semaphore：它的 acquire 是协程，拿不到「立刻失败」的语义，
    wait_for(timeout=0) 会在可抢到的情况下也超时。
    """

    def __init__(self, limit):
        self.limit = limit
        self.used = 0

    async def acquire(self):
        if self.used >= self.limit:
            return False
        self.used += 1
        return True

    def release(self):
        if self.used > 0:
            self.used -= 1


_inflight = None
_inflight_loop = None
_client_cache = {}          # loop -> AsyncClient，复用连接池


def _semaphore():
    """按事件循环懒建计数：换循环（测试里每个 asyncio.run）时重建。"""
    global _inflight, _inflight_loop
    if MAX_INFLIGHT <= 0:
        return None
    loop = asyncio.get_running_loop()
    if _inflight is None or _inflight_loop is not loop:
        _inflight = _Cap(MAX_INFLIGHT)
        _inflight_loop = loop
    return _inflight


async def _try_acquire():
    """非阻塞抢槽位：拿不到立刻返回 False，不排队。"""
    cap = _semaphore()
    if cap is None:
        return True
    return await cap.acquire()


def _release():
    if _inflight is not None:
        _inflight.release()


def _client():
    """每个事件循环复用一个 client：每请求新建等于每请求一次 TLS 握手。

    2000 并发时这会直接把排空时间翻倍（实测 15.6s vs 上游 8s）。
    """
    if TEST_TRANSPORT is not None:          # 用例注入的 transport 不能复用
        return httpx.AsyncClient(transport=TEST_TRANSPORT, timeout=TIMEOUT,
                                 follow_redirects=False)
    loop = asyncio.get_running_loop()
    client = _client_cache.get(loop)
    if client is None:
        # httpx 不认 REQUESTS_CA_BUNDLE（那是 requests 的约定），容器里要显式给 CA
        ca_bundle = os.getenv("REQUESTS_CA_BUNDLE") or os.getenv("SSL_CERT_FILE")
        client = httpx.AsyncClient(
            timeout=TIMEOUT, follow_redirects=False, verify=ca_bundle or True,
            limits=httpx.Limits(max_connections=MAX_INFLIGHT + 64,
                                max_keepalive_connections=MAX_INFLIGHT + 64))
        _client_cache[loop] = client
    return client


def _redact(text):
    """与 Flask 版同一套脱敏（复用 core 的实现，避免两处规则漂移）。"""
    return core._redact(text)


def _check_access(u):
    """返回 (允许?, 是否 pass_by, 拒绝响应)。名单语义与 Flask 版一致。"""
    matched = core.check_url(u)
    if not matched:
        return False, False, Response("Invalid input.", status_code=403)

    groups = tuple(matched.groups())
    if core.white_list:
        for item in core.white_list:
            if groups[:len(item)] == item or (item[0] == "*" and len(groups) == 2 and groups[1] == item[1]):
                break
        else:
            return False, False, Response("Forbidden by white list.", status_code=403)
    for item in core.black_list:
        if groups[:len(item)] == item or (item[0] == "*" and len(groups) == 2 and groups[1] == item[1]):
            return False, False, Response("Forbidden by black list.", status_code=403)
    pass_by = any(groups[:len(item)] == item or (item[0] == "*" and len(groups) == 2 and groups[1] == item[1])
                  for item in core.pass_list)
    return True, pass_by, None


def _jsdelivr_redirect(u, pass_by):
    if (core.jsdelivr or pass_by) and core.exp2.match(u):
        return RedirectResponse(u.replace("/blob/", "@", 1)
                               .replace("github.com", "cdn.jsdelivr.net/gh", 1), status_code=302)
    if (core.jsdelivr or pass_by) and core.exp4.match(u):
        rewritten = core.re.sub(r"(\.com/.*?/.+?)/(.+?/)", r"\1@\2", u, 1)
        rewritten = (rewritten.replace("raw.githubusercontent.com", "cdn.jsdelivr.net/gh", 1)
                     .replace("raw.github.com", "cdn.jsdelivr.net/gh", 1))
        return RedirectResponse(rewritten, status_code=302)
    return None


def _upstream_url(u, request: Request):
    # Flask 版是 u + request.url.replace(request.base_url, '', 1)，
    # 而 Werkzeug 的 base_url 含 path、不含 query——所以这里只追加 query。
    # u 本身已经是完整的上游 URL（含 path）。
    url = u
    raw_query = request.url.query
    if raw_query:
        url += "?" + raw_query
    if url.startswith("https:/") and not url.startswith("https://"):
        url = "https://" + url[7:]
    return url


def _forward_headers(request: Request):
    headers = dict(request.headers)
    headers.pop("host", None)
    return headers


def _rewrite_location(location):
    if core.check_url(location):
        return "/" + location
    return None


async def handler(request: Request):
    raw = request.path_params["path"]
    u = raw if raw.startswith("http") else "https://" + raw
    if u.rfind("://", 3, 9) == -1:
        u = u.replace("s:/", "s://", 1)

    allowed, pass_by, deny = _check_access(u)
    if not allowed:
        return deny

    redirect = _jsdelivr_redirect(u, pass_by)
    if redirect is not None:
        return redirect
    if core.exp2.match(u):
        u = u.replace("/blob/", "/raw/", 1)
    if pass_by:
        return RedirectResponse(_upstream_url(u, request), status_code=302)

    u = core.quote(u, safe="/:")

    if not await _try_acquire():
        return Response("too many in-flight requests", status_code=503,
                        headers={"Retry-After": "1"})

    try:
        url = _upstream_url(u, request)
        client = _client()
        upstream = await client.send(
            client.build_request(request.method, url,
                                 headers=_forward_headers(request),
                                 content=await request.body()),
            stream=True)
    except Exception as exc:
        _release()
        detail = _redact(str(exc))
        sys.stderr.write("[gh-proxy] upstream failure: %s host=%s path=%s\n"
                         % (type(exc).__name__, request.headers.get("host"), request.url.path))
        body = "server error: %s: %s" % (type(exc).__name__, detail) if detail else \
            "server error: %s" % type(exc).__name__
        return Response(body, status_code=500, media_type="text/plain")

    # 只剥 hop-by-hop 头；Content-Length 要原样留给客户端（S1-04：上游头一个不少）
    headers = {k: v for k, v in upstream.headers.items()
               if k.lower() not in ("transfer-encoding", "connection")}

    length = upstream.headers.get("content-length")
    if length and int(length) > core.size_limit:
        await upstream.aclose()
        _release()
        return RedirectResponse(_upstream_url(u, request), status_code=302)

    location = upstream.headers.get("location")
    if location:
        internal = _rewrite_location(location)
        await upstream.aclose()
        if internal is not None:
            _release()
            headers["location"] = internal
            return Response(b"", status_code=upstream.status_code, headers=headers)
        # 外域 Location：跟随一次（Flask 版的 proxy(_location, True)）
        try:
            followed = await client.get(location)
        finally:
            _release()
        return Response(followed.content, status_code=followed.status_code,
                        headers={k: v for k, v in followed.headers.items()
                                 if k.lower() not in ("content-length", "transfer-encoding",
                                                      "connection")})

    async def body_stream():
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            await upstream.aclose()
            _release()

    return StreamingResponse(body_stream(), status_code=upstream.status_code, headers=headers)


async def index(request: Request):
    query = request.url.query
    if query.startswith("q="):
        return RedirectResponse("/" + query[2:], status_code=302)
    return Response(core.index_html, media_type="text/html")


async def icon(request: Request):
    return Response(core.icon_r, media_type="image/vnd.microsoft.icon")


app = Starlette(routes=[
    Route("/", index),
    Route("/favicon.ico", icon),
    Route("/{path:path}", handler, methods=["GET", "POST", "HEAD"]),
])
