# -*- coding: utf-8 -*-
import json
import os
import re
import socket
import ssl
import sys
import threading
import time
import uuid
from datetime import datetime, timezone

import certifi
import requests
from flask import Flask, Response, g, redirect, request
from requests.adapters import HTTPAdapter
from requests.exceptions import (
    ChunkedEncodingError,
    ContentDecodingError, ConnectionError, StreamConsumedError)
from requests.utils import (
    stream_decode_response_unicode, iter_slices, CaseInsensitiveDict)
from urllib3.exceptions import (
    DecodeError, ReadTimeoutError, ProtocolError)
from urllib.parse import quote, urlsplit

try:
    import uwsgi
except ImportError:
    uwsgi = None

# config
# 分支文件使用jsDelivr镜像的开关，0为关闭，默认关闭
jsdelivr = 0
size_limit = 1024 * 1024 * 1024 * 999  # 允许的文件大小，默认999GB，相当于无限制了 https://github.com/hunshcn/gh-proxy/issues/8

"""
  先生效白名单再匹配黑名单，pass_list匹配到的会直接302到jsdelivr而忽略设置
  生效顺序 白->黑->pass，可以前往https://github.com/hunshcn/gh-proxy/issues/41 查看示例
  每个规则一行，可以封禁某个用户的所有仓库，也可以封禁某个用户的特定仓库，下方用黑名单示例，白名单同理
  user1 # 封禁user1的所有仓库
  user1/repo1 # 封禁user1的repo1
  */repo1 # 封禁所有叫做repo1的仓库
"""
white_list = '''
'''
black_list = '''
'''
pass_list = '''
'''

HOST = '127.0.0.1'  # 监听地址，建议监听本地然后由web服务器反代
PORT = 80  # 监听端口
ASSET_URL = 'https://hunshcn.github.io/gh-proxy'  # 主页

white_list = [tuple([x.replace(' ', '') for x in i.split('/')]) for i in white_list.split('\n') if i]
black_list = [tuple([x.replace(' ', '') for x in i.split('/')]) for i in black_list.split('\n') if i]
pass_list = [tuple([x.replace(' ', '') for x in i.split('/')]) for i in pass_list.split('\n') if i]
app = Flask(__name__)
CHUNK_SIZE = 1024 * 10
index_html = requests.get(ASSET_URL, timeout=10).text
icon_r = requests.get(ASSET_URL + '/favicon.ico', timeout=10).content
exp1 = re.compile(r'^(?:https?://)?github\.com/(?P<author>.+?)/(?P<repo>.+?)/(?:releases|archive)/.*$')
exp2 = re.compile(r'^(?:https?://)?github\.com/(?P<author>.+?)/(?P<repo>.+?)/(?:blob|raw)/.*$')
exp3 = re.compile(r'^(?:https?://)?github\.com/(?P<author>.+?)/(?P<repo>.+?)/(?:info|git-).*$')
exp4 = re.compile(r'^(?:https?://)?raw\.(?:githubusercontent|github)\.com/(?P<author>.+?)/(?P<repo>.+?)/.+?/.+$')
exp5 = re.compile(r'^(?:https?://)?gist\.(?:githubusercontent|github)\.com/(?P<author>.+?)/.+?/.+$')

requests.sessions.default_headers = lambda: CaseInsensitiveDict()

REQUEST_ID_HEADER = 'X-Request-Id'
REQUEST_ID_RE = re.compile(r'^[A-Za-z0-9._-]{1,64}$')


def _worker_id():
    if uwsgi is not None:
        try:
            return uwsgi.worker_id()
        except Exception:
            pass
    return os.getpid()


def _client_ip():
    """XFF 可被客户端伪造，仅用于排障；可信来源需由 nginx 注入（#3271）。"""
    forwarded = request.headers.get('X-Forwarded-For', '')
    if forwarded:
        return forwarded.split(',')[0].strip()[:64]
    return (request.remote_addr or '')[:64]


def _safe_target(url):
    """只保留 host 和 path，避免把 userinfo、query 里的 token 写进日志。"""
    try:
        parts = urlsplit(url)
        return (parts.hostname or '')[:255], parts.path[:512]
    except Exception:
        return '', ''


def _set_upstream(url):
    g.upstream_host, g.upstream_path = _safe_target(url)


def _write_access_log(fields):
    """同步写一行 JSON 到 stdout 并 flush（约 500 B，一次 write 系统调用）。

    不做异步/缓冲：访问日志的用途是故障后复盘，worker 被 harakiri/重启杀掉时缓冲里的行会丢；
    stdout 阻塞只发生在容器日志链路本身卡住，那时 nginx/uWSGI 自己的日志同样会阻塞。
    流式请求在响应发完后才写（见 AccessLogStream），不影响客户端延迟。
    """
    payload = {
        'ts': datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z'),
    }
    payload.update(fields)
    try:
        # ensure_ascii=True：stdout 编码不确定时宁可转义，也不让整行日志被吞掉
        sys.stdout.write(json.dumps(payload, ensure_ascii=True, separators=(',', ':')) + '\n')
        sys.stdout.flush()
    except Exception:
        # 日志失败不能影响代理请求本身
        pass


def _close_quietly(obj):
    try:
        if obj is not None:
            obj.close()
    except Exception:
        pass


# O3 分阶段耗时。TLS 握手的起止由 _TimedSSLContext 在 ssl.SSLContext.wrap_socket 上打点：
# urllib3 握手必经这个标准库公开方法，调用时刻 ≈ TCP 建连完成，返回时刻 = 握手完成。
# 不替换 urllib3 的连接类，也不碰它的私有成员。DNS 与 TCP 建连绑定在一次
# socket.create_connection 中，合并为 connect。
_phase_local = threading.local()
# None = 尚未自检；True/False = 计时钩子是否仍然生效（见 _check_timing_hooks）
_timing_hooks_active = None
_hooks_warned = False


def _reset_phases():
    _phase_local.ctx = None
    _phase_local.started = None


def _handshake_uses_ctx(url):
    """这次回源的 TLS 握手是否会经过我们注入的 SSLContext。

    http 上游不握手；设了 HTTP(S)_PROXY 时 requests 改用 ProxyManager，连接池参数也不带
    ssl_context。两种情况下 ctx 上的时间戳都不存在，不能拿来做阶段判断。
    """
    return url.lower().startswith('https://') and not requests.utils.get_environ_proxies(url)


def _check_timing_hooks(ctx, url):
    """自检：https 回源拿到响应头时握手必然已经完成，此时没有握手时间戳，说明 urllib3
    已不再经 ssl_context.wrap_socket() 握手，分阶段计时失效。之后 phases 只保留能测到的段，
    error_stage 不再猜测（记 unknown），并且每个进程只告警一次。自检本身出错同样按失效处理。
    """
    global _timing_hooks_active, _hooks_warned
    if _timing_hooks_active is not None or ctx is None:
        return
    try:
        # http 上游、经代理都不是钩子失效，不做判断
        if not _handshake_uses_ctx(url):
            return
        _timing_hooks_active = ctx.tls_ended is not None
    except Exception:
        _timing_hooks_active = False
    if not _timing_hooks_active and not _hooks_warned:
        _hooks_warned = True
        sys.stderr.write('[gh-proxy] timing hooks inactive: '
                         'phases reduced to ttfb_ms/transfer_ms, error_stage unknown\n')


def _tls_marks():
    """握手开始/结束相对请求起点的秒数；握手未开始或计时不可用时返回 None。"""
    ctx = getattr(_phase_local, 'ctx', None)
    started = getattr(_phase_local, 'started', None)
    if ctx is None or started is None or ctx.tls_started is None or _timing_hooks_active is False:
        return None
    return ctx.tls_started - started, (None if ctx.tls_ended is None else ctx.tls_ended - started)


def _collect_phases(header_s=None):
    """各阶段毫秒数。header_s 是从发出请求到收到响应头的耗时。

    没有握手时间戳（http 上游、经代理、钩子失效或测试替身）时只给出能测到的段：
    省略 connect_ms/tls_ms，ttfb_ms 包含建连时间。
    """
    marks = _tls_marks()
    collected = {}
    if marks is not None:
        collected['connect_ms'] = round(max(0.0, marks[0]) * 1000, 1)
        if marks[1] is not None:
            collected['tls_ms'] = round(max(0.0, marks[1] - marks[0]) * 1000, 1)
    if header_s is not None:
        # 请求发出 -> 收到响应头，扣除建连与握手，避免与上面两段重复计时
        handshake_s = marks[1] if marks is not None and marks[1] is not None else 0.0
        collected['ttfb_ms'] = round(max(0.0, header_s - handshake_s) * 1000, 1)
    return collected


def _exc_chain(e):
    """展开 requests/urllib3 的多层包装，找到最内层真正的错误。"""
    seen = set()
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        yield e
        args = getattr(e, 'args', ())
        # urllib3 的 ProtocolError 形如 ('Connection aborted.', ConnectionResetError(104))，
        # 真正的错误在 args[1]，所以要遍历全部 args 而不只看第一个。
        nxt = next((a for a in args if isinstance(a, BaseException)), None)
        e = nxt or e.__cause__ or e.__context__


def _exc_errno(e):
    """取链上第一个带 errno 的 OSError 的 errno/strerror：RST(104)、超时(110)、DNS(-2/-3) 靠它区分。

    链上没有带 errno 的 OSError 时（如 urllib3 的 RemoteDisconnected）改记最内层的
    「类型名: 描述」，否则日志里只剩一个 ConnectionError，无法区分「对端关闭」和其他失败。
    返回的文本已经过 _redact：它会写进访问日志，与 500 body 用同一套脱敏规则。
    """
    innermost = None
    for item in _exc_chain(e):
        innermost = item
        if isinstance(item, socket.gaierror):
            return item.errno, _redact(item.strerror or str(item))
        code = getattr(item, 'errno', None)
        if isinstance(code, int):
            return code, _redact(getattr(item, 'strerror', None) or str(item))
    if innermost is None:
        return None, None
    text = str(innermost)
    name = type(innermost).__name__
    return None, _redact('%s: %s' % (name, text) if text else name)


class UpstreamProtocolError(Exception):
    """上游响应头不合法（如非数字的 Content-Length），按 header 阶段失败处理。"""


def _error_stage(e):
    """判定失败发生在哪一步，而不是只看异常类型。

    握手时间戳给出边界：没进入握手是 connect，进入但没完成是 tls，握手完成后才失败是 header。
    没有时间戳可用（http 上游、经代理、计时钩子失效或测试替身）时记 unknown，不猜。
    """
    for item in _exc_chain(e):
        if isinstance(item, socket.gaierror):
            return 'dns'
    ctx = getattr(_phase_local, 'ctx', None)
    if ctx is None or _timing_hooks_active is False:
        return 'unknown'
    if ctx.tls_started is None:
        return 'connect'
    if ctx.tls_ended is None:
        return 'tls'
    return 'header'


_UPSTREAM_OUTCOME = {
    'dns': 'upstream_dns_error',
    'connect': 'upstream_connect_error',
    'tls': 'upstream_tls_error',
    'header': 'upstream_header_error',
    'unknown': 'upstream_error',
}


class _TimedSSLContext(ssl.SSLContext):
    """在 TLS 握手前后打点的 SSLContext。

    urllib3 握手时调用 `ssl_context.wrap_socket()`——标准库的公开方法：被调用的时刻
    ≈ TCP 建连完成，返回的时刻 = 握手完成。握手抛异常时只有 tls_started 被写入，
    _error_stage 据此把失败归到 tls 阶段。参数与返回值原样透传，不改任何握手行为。
    """

    tls_started = None
    tls_ended = None

    def wrap_socket(self, *args, **kwargs):
        self.tls_started = time.perf_counter()
        sock = super().wrap_socket(*args, **kwargs)
        self.tls_ended = time.perf_counter()
        return sock


class _TimedAdapter(HTTPAdapter):
    """把 _TimedSSLContext 交给 urllib3（HTTPSConnection(ssl_context=...)）。

    只重写 init_poolmanager 追加一个连接池参数，与 requests-toolbelt 的
    SourceAddressAdapter 同一写法；urllib3 自己的连接类照常运行。
    """

    def __init__(self, ssl_context):
        self.ssl_context = ssl_context
        super().__init__()

    def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):
        super().init_poolmanager(connections, maxsize, block, ssl_context=self.ssl_context, **pool_kwargs)


def _new_session():
    """新建回源用的 Session，挂上计时适配器。

    独立成模块级函数，测试用它替换上游（相当于替换 requests.request）。
    计时适配器构造失败时保留 requests 默认适配器：只丢 phases，不影响代理。
    校验与 requests 默认一致（certifi 的 CA、校验主机名），只是换成能打点的上下文。
    """
    session = requests.Session()
    try:
        ctx = _TimedSSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.load_verify_locations(certifi.where())
        session.mount('https://', _TimedAdapter(ctx))
        # 失败路径拿不到 session，_session_request 从这里取上下文
        session.ghp_ssl_ctx = ctx
    except Exception as e:
        session.ghp_ssl_ctx = None
        sys.stderr.write('[gh-proxy] timing disabled: %s\n' % type(e).__name__)
    return session


def _session_request(**kwargs):
    """每个请求一个 Session（与 requests.request 一致，不复用连接）。

    返回 (response, session, 到响应头的耗时)，调用方负责关闭 session。
    """
    session = _new_session()
    url = kwargs.get('url') or ''
    # 失败时 session 已被关闭且调用方拿不到它，握手时间戳与请求起点放在线程局部，
    # 供 _error_stage / _collect_phases 读取。只有握手真的会经过这个 SSLContext 时才记它，
    # 否则「没有握手时间戳」会把 http 上游 / 经代理的失败误判成 connect。
    ctx = getattr(session, 'ghp_ssl_ctx', None)
    try:
        if not _handshake_uses_ctx(url):
            ctx = None
    except Exception:
        ctx = None
    _phase_local.ctx = ctx
    _phase_local.started = time.perf_counter()
    try:
        resp = session.request(**kwargs)
    except Exception:
        _close_quietly(session)
        raise
    header_s = time.perf_counter() - _phase_local.started
    _check_timing_hooks(_phase_local.ctx, url)
    return resp, session, header_s


@app.before_request
def _init_request_context():
    rid = request.headers.get(REQUEST_ID_HEADER, '')
    if not REQUEST_ID_RE.match(rid):
        rid = uuid.uuid4().hex
    g.rid = rid
    g.started_at = time.monotonic()
    g.kind = 'other'
    g.upstream_host = ''
    g.upstream_path = ''
    g.outcome = 'ok'
    g.error = None
    g.hops = 0
    g.streaming = False
    g.bodyless = False
    g.phases = None
    g.error_stage = None
    g.errno = None
    g.error_detail = None
    g.waited_ms = None


@app.after_request
def _log_access(response):
    response.headers[REQUEST_ID_HEADER] = g.get('rid', '')
    # 流式响应由 generate() 在传输结束后记录，这里跳过
    if g.get('streaming'):
        return response
    content_length = response.content_length
    _write_access_log({
        'rid': g.get('rid', ''),
        'kind': g.get('kind', 'other'),
        'method': request.method,
        'upstream_host': g.get('upstream_host', ''),
        'path': g.get('upstream_path', ''),
        'status': response.status_code,
        'outcome': g.get('outcome', 'ok'),
        'error': g.get('error'),
        # 失败阶段 + errno：区分 DNS/连不上/握手/等响应头/传 body
        'error_stage': g.get('error_stage'),
        'errno': g.get('errno'),
        'error_detail': g.get('error_detail'),
        'waited_ms': g.get('waited_ms'),
        # HEAD/1xx/204/304 不发送响应体，字节数固定为 0
        'bytes_sent': 0 if g.get('bodyless') else (content_length or 0),
        'content_length': content_length,
        'truncated': False,
        'hops': g.get('hops', 0),
        'duration_ms': int((time.monotonic() - g.get('started_at', time.monotonic())) * 1000),
        'phases': g.get('phases'),
        'worker': _worker_id(),
        'client_ip': _client_ip(),
    })
    return response


@app.route('/')
def index():
    g.kind = 'index'
    if 'q' in request.args:
        return redirect('/' + request.args.get('q'))
    return index_html


@app.route('/favicon.ico')
def icon():
    g.kind = 'icon'
    return Response(icon_r, content_type='image/vnd.microsoft.icon')


def iter_content(self, chunk_size=1, decode_unicode=False):
    """rewrite requests function, set decode_content with False"""

    def generate():
        # Special case for urllib3.
        if hasattr(self.raw, 'stream'):
            try:
                for chunk in self.raw.stream(chunk_size, decode_content=False):
                    yield chunk
            except ProtocolError as e:
                raise ChunkedEncodingError(e)
            except DecodeError as e:
                raise ContentDecodingError(e)
            except ReadTimeoutError as e:
                raise ConnectionError(e)
        else:
            # Standard file-like object.
            while True:
                chunk = self.raw.read(chunk_size)
                if not chunk:
                    break
                yield chunk

        self._content_consumed = True

    if self._content_consumed and isinstance(self._content, bool):
        raise StreamConsumedError()
    elif chunk_size is not None and not isinstance(chunk_size, int):
        raise TypeError("chunk_size must be an int, it is instead a %s." % type(chunk_size))
    # simulate reading small chunks of the content
    reused_chunks = iter_slices(self._content, chunk_size)

    stream_chunks = generate()

    chunks = reused_chunks if self._content_consumed else stream_chunks

    if decode_unicode:
        chunks = stream_decode_response_unicode(chunks, self)

    return chunks


class AccessLogStream(object):
    """包装上游响应体，保证完成日志恰好写一条。

    Werkzeug 对 HEAD/1xx/204/304 直接丢弃响应体，客户端也可能在首字节前断开；
    这两种情况下生成器从未启动，close() 不会触发 generator 的 finally。
    用普通可迭代对象显式实现 close()，才能真正兜住“一条日志都没有”的场景。
    """

    def __init__(self, resp, fields, content_length, started_at, session=None):
        self._resp = resp
        self._iter = iter_content(resp, chunk_size=CHUNK_SIZE)
        self._fields = fields
        self._content_length = content_length
        self._started_at = started_at
        self._session = session
        self._sent = 0
        self._read_s = 0.0
        self._outcome = 'ok'
        self._error = None
        self._error_stage = None
        self._errno = None
        self._error_detail = None
        self._waited_ms = None
        self._last_progress = time.monotonic()
        self._done = False

    def __iter__(self):
        return self

    def _record_error(self, e, outcome):
        self._outcome = outcome
        self._error = type(e).__name__
        self._error_stage = 'body'
        self._errno, self._error_detail = _exc_errno(e)
        # 距上一次收到上游数据的间隔，即“停了多久”
        self._waited_ms = int((time.monotonic() - self._last_progress) * 1000)

    def __next__(self):
        started = time.perf_counter()
        try:
            chunk = next(self._iter)
        except StopIteration:
            self._read_s += time.perf_counter() - started
            self._finish()
            raise
        except (ChunkedEncodingError, ContentDecodingError, ConnectionError) as e:
            self._read_s += time.perf_counter() - started
            self._record_error(e, 'upstream_reset')
            self._finish()
            raise
        except Exception as e:
            self._read_s += time.perf_counter() - started
            self._record_error(e, 'upstream_error')
            self._finish()
            raise
        self._read_s += time.perf_counter() - started
        self._sent += len(chunk)
        self._last_progress = time.monotonic()
        return chunk

    def close(self):
        try:
            close = getattr(self._iter, 'close', None)
            if close is not None:
                close()
        except Exception:
            pass
        if not self._done and self._outcome == 'ok':
            # 客户端断开：记下距最后一次收到上游数据的间隔
            self._waited_ms = int((time.monotonic() - self._last_progress) * 1000)
        # 已正常结束或已因异常记录过时，_finish 内部会直接返回
        self._finish('client_disconnect')

    def _finish(self, outcome=None):
        if self._done:
            return
        self._done = True
        if outcome is not None and self._outcome == 'ok':
            self._outcome = outcome
        truncated = self._content_length is not None and self._sent < self._content_length
        if truncated and self._outcome == 'ok':
            self._outcome = 'upstream_truncated'
        _close_quietly(self._resp)
        _close_quietly(self._session)
        phases = dict(self._fields.get('phases') or {})
        phases['transfer_ms'] = round(self._read_s * 1000, 1)
        fields = dict(self._fields)
        fields.update({
            'outcome': self._outcome,
            'error': self._error,
            'error_stage': self._error_stage,
            'errno': self._errno,
            'error_detail': self._error_detail,
            'waited_ms': self._waited_ms,
            'bytes_sent': self._sent,
            'content_length': self._content_length,
            'truncated': truncated,
            'duration_ms': int((time.monotonic() - self._started_at) * 1000),
            'phases': phases,
        })
        _write_access_log(fields)


def check_url(u):
    for exp in (exp1, exp2, exp3, exp4, exp5):
        m = exp.match(u)
        if m:
            return m
    return False


@app.route('/<path:u>', methods=['GET', 'POST'])
def handler(u):
    g.kind = 'policy'
    u = u if u.startswith('http') else 'https://' + u
    if u.rfind('://', 3, 9) == -1:
        u = u.replace('s:/', 's://', 1)  # uwsgi会将//传递为/
    pass_by = False
    m = check_url(u)
    if m:
        m = tuple(m.groups())
        if white_list:
            for i in white_list:
                if m[:len(i)] == i or i[0] == '*' and len(m) == 2 and m[1] == i[1]:
                    break
            else:
                g.outcome = 'policy_denied'
                return Response('Forbidden by white list.', status=403)
        for i in black_list:
            if m[:len(i)] == i or i[0] == '*' and len(m) == 2 and m[1] == i[1]:
                g.outcome = 'policy_denied'
                return Response('Forbidden by black list.', status=403)
        for i in pass_list:
            if m[:len(i)] == i or i[0] == '*' and len(m) == 2 and m[1] == i[1]:
                pass_by = True
                break
    else:
        g.outcome = 'invalid_input'
        return Response('Invalid input.', status=403)

    if (jsdelivr or pass_by) and exp2.match(u):
        u = u.replace('/blob/', '@', 1).replace('github.com', 'cdn.jsdelivr.net/gh', 1)
        g.kind = 'redirect'
        _set_upstream(u)
        return redirect(u)
    elif (jsdelivr or pass_by) and exp4.match(u):
        u = re.sub(r'(\.com/.*?/.+?)/(.+?/)', r'\1@\2', u, 1)
        _u = u.replace('raw.githubusercontent.com', 'cdn.jsdelivr.net/gh', 1)
        u = u.replace('raw.github.com', 'cdn.jsdelivr.net/gh', 1) if _u == u else _u
        g.kind = 'redirect'
        _set_upstream(u)
        return redirect(u)
    else:
        if exp2.match(u):
            u = u.replace('/blob/', '/raw/', 1)
        if pass_by:
            url = u + request.url.replace(request.base_url, '', 1)
            if url.startswith('https:/') and not url.startswith('https://'):
                url = 'https://' + url[7:]
            g.kind = 'redirect'
            _set_upstream(url)
            return redirect(url)
        u = quote(u, safe='/:')
        return proxy(u)


# 回源失败时，异常文本里会带 URL 与请求头片段。这一段把可能含凭据的部分换掉：
# userinfo、query 里的 token/sig/key/password、Bearer / Basic 的值。
# 注意：脱敏是**事后擦除**，规则漏一种就漏一种；S2-09 的界限要跟着扩。
_SENSITIVE_PAIR = re.compile(
    r"(?i)([A-Za-z0-9_.~-]*(?:token|auth|secret|sig|key|password|credential)[A-Za-z0-9_.~-]*=)([^&\s'\"]*)")


def _redact(text):
    """把异常文本里可能含凭据的片段替换成 ***，其余保留（可读性）。"""
    if not text:
        return ""
    text = re.sub(r"(?i)(://)[^/@\s]+@", r"\1***@", text)          # scheme://user:pass@host
    text = _SENSITIVE_PAIR.sub(lambda m: m.group(1) + "***", text)    # token=xxx（含 ?/& 前缀）
    text = re.sub(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]+", r"\1***", text)
    text = re.sub(r"(?i)(Basic\s+)[A-Za-z0-9+/=]+", r"\1***", text)
    return text


def proxy(u, allow_redirects=False, hop=0):
    rid = g.rid
    started_at = g.started_at
    method = request.method
    client_ip = _client_ip()
    worker = _worker_id()
    g.kind = 'proxy'
    g.hops = hop
    headers = {}
    r_headers = dict(request.headers)
    for key in list(r_headers):
        if key.lower() in ('host', REQUEST_ID_HEADER.lower()):
            r_headers.pop(key)
    r_headers[REQUEST_ID_HEADER] = rid
    r = None
    session = None
    phase_started = time.perf_counter()
    _reset_phases()
    # 多跳时清掉上一跳的阶段数据，异常日志必须是失败那一跳的
    g.phases = None
    try:
        url = u + request.url.replace(request.base_url, '', 1)
        if url.startswith('https:/') and not url.startswith('https://'):
            url = 'https://' + url[7:]
        host, path = _safe_target(url)
        g.upstream_host, g.upstream_path = host, path
        r, session, header_s = _session_request(
            method=method, url=url, data=request.data, headers=r_headers,
            stream=True, allow_redirects=allow_redirects)
        g.phases = _collect_phases(header_s)
        headers = dict(r.headers)

        raw_content_length = r.headers.get('Content-Length')
        try:
            content_length = int(raw_content_length) if raw_content_length is not None else None
        except ValueError:
            content_length = None
        if raw_content_length is not None and content_length is None:
            # 非法 Content-Length 是上游的协议错误，不能按未知长度放行：那会跳过 size_limit，
            # 而且这个头原样转给客户端后 nginx 也会判为无效响应。按上游失败处理。
            raise UpstreamProtocolError('invalid Content-Length: %r' % raw_content_length[:32])

        if content_length is not None and content_length > size_limit:
            g.kind = 'redirect'
            _close_quietly(r)
            _close_quietly(session)
            return redirect(u + request.url.replace(request.base_url, '', 1))

        if 'Location' in r.headers:
            _location = r.headers.get('Location')
            if check_url(_location):
                headers['Location'] = '/' + _location
            else:
                _close_quietly(r)
                _close_quietly(session)
                return proxy(_location, True, hop + 1)

        # HEAD/1xx/204/304 不会发送响应体，Werkzeug 会丢弃返回的迭代器，
        # 迭代器上的日志逻辑不会执行。这里按非流式处理：关闭上游连接，
        # 由 after_request 记一条日志（bytes_sent=0）。
        if method == 'HEAD' or r.status_code < 200 or r.status_code in (204, 304):
            g.bodyless = True
            _close_quietly(r)
            _close_quietly(session)
            return Response(iter(()), headers=headers, status=r.status_code)

        stream = AccessLogStream(r, {
            'rid': rid,
            'kind': 'proxy',
            'method': method,
            'upstream_host': host,
            'path': path,
            'status': r.status_code,
            'hops': hop,
            'worker': worker,
            'client_ip': client_ip,
            'phases': g.phases,
        }, content_length, started_at, session)
        response = Response(stream, headers=headers, status=r.status_code)
        # 构造成功后再标记为流式，避免构造失败时 500 响应被 after_request 跳过日志
        g.streaming = True
        return response
    except Exception as e:
        waited_ms = int((time.perf_counter() - phase_started) * 1000)
        # 按握手时间戳判断卡在哪一步；只看异常类型会把
        # “等响应头被 reset”误记成“连不上”。
        if isinstance(e, ConnectionError):
            stage = _error_stage(e)
            g.outcome = _UPSTREAM_OUTCOME[stage]
        elif isinstance(e, UpstreamProtocolError):
            stage = 'header'
            g.outcome = _UPSTREAM_OUTCOME[stage]
        else:
            stage = None
            g.outcome = 'upstream_error'
        g.phases = _collect_phases()
        g.error = type(e).__name__
        g.error_stage = stage
        g.errno, g.error_detail = _exc_errno(e)
        g.waited_ms = waited_ms
        # 响应已拿到但后续（读 headers、构造 Response）抛异常时，Session.close()
        # 关不掉已 checkout 的连接，需要显式关闭响应。
        _close_quietly(r)
        _close_quietly(session)
        # body 保留可读信息（异常类型 + 脱敏后的文本），便于调用方判断失败原因；
        # 凭据由 _redact 擦除（S2-09）。用 text/plain 而不是 text/html：
        # 这段文本会含客户端带进来的 path/query，按 HTML 返回等于把用户输入当标记渲染。
        detail = _redact(str(e))
        sys.stderr.write('[gh-proxy] upstream failure: %s host=%s path=%s\n'
                         % (type(e).__name__, request.host, request.path))
        body = 'server error: %s: %s' % (type(e).__name__, detail) if detail else \
            'server error: %s' % type(e).__name__
        return Response(body, status=500, content_type='text/plain; charset=UTF-8')

app.debug = True
if __name__ == '__main__':
    app.run(host=HOST, port=PORT)
