# -*- coding: utf-8 -*-
import json
import os
import re
import socket
import sys
import threading
import time
import uuid
from datetime import datetime, timezone

import requests
from flask import Flask, Response, g, redirect, request
from requests.adapters import HTTPAdapter
from requests.exceptions import (
    ChunkedEncodingError,
    ContentDecodingError, ConnectionError, StreamConsumedError)
from requests.utils import (
    stream_decode_response_unicode, iter_slices, CaseInsensitiveDict)
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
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


# O3 分阶段耗时。DNS 与 TCP 建连在 urllib3 里绑定在一次 socket.create_connection
# 中，合并为 connect；TLS 用 connect() 总耗时减去 TCP 部分近似（urllib3 不单独暴露握手）。
_phase_local = threading.local()


def _reset_phases():
    _phase_local.phases = {}
    _phase_local.stages = set()


def _record_phase(name, seconds):
    phases = getattr(_phase_local, 'phases', None)
    if phases is None:
        phases = {}
        _phase_local.phases = phases
    phases[name] = phases.get(name, 0.0) + seconds


def _mark_stage(name):
    """记录已成功走完的阶段，失败时据此判断卡在哪一步。"""
    stages = getattr(_phase_local, 'stages', None)
    if stages is None:
        stages = set()
        _phase_local.stages = stages
    stages.add(name)


def _collect_phases(header_s=None):
    phases = getattr(_phase_local, 'phases', None) or {}
    connect_s = phases.get('connect_s', 0.0)
    tls_s = phases.get('tls_s', 0.0)
    collected = {
        'connect_ms': round(connect_s * 1000, 1),
        'tls_ms': round(tls_s * 1000, 1),
    }
    if header_s is not None:
        # 请求发出 -> 收到响应头，扣除建连与握手，避免与上面两段重复计时
        collected['ttfb_ms'] = round(max(0.0, header_s - connect_s - tls_s) * 1000, 1)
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


def _error_stage(e):
    """判定失败发生在哪一步，而不是只看异常类型。"""
    for item in _exc_chain(e):
        if isinstance(item, socket.gaierror):
            return 'dns'
    stages = getattr(_phase_local, 'stages', set())
    if 'connect' not in stages:
        return 'connect'
    if 'tls' not in stages and 'tls_skipped' not in stages:
        return 'tls'
    return 'header'


_UPSTREAM_OUTCOME = {
    'dns': 'upstream_dns_error',
    'connect': 'upstream_connect_error',
    'tls': 'upstream_tls_error',
    'header': 'upstream_header_error',
}


class _TimedHTTPConnection(HTTPConnection):
    def _new_conn(self):
        started = time.perf_counter()
        try:
            conn = super()._new_conn()
        finally:
            _record_phase('connect_s', time.perf_counter() - started)
        _mark_stage('connect')
        # plain HTTP 没有 TLS 阶段，显式标记跳过，避免等响应头失败被归到 tls
        _mark_stage('tls_skipped')
        return conn


class _TimedHTTPSConnection(HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._tcp_s = 0.0

    def _new_conn(self):
        started = time.perf_counter()
        try:
            conn = super()._new_conn()
        finally:
            self._tcp_s = time.perf_counter() - started
            _record_phase('connect_s', self._tcp_s)
        _mark_stage('connect')
        return conn

    def connect(self):
        started = time.perf_counter()
        try:
            super().connect()
        finally:
            # urllib3 把 TCP 与 TLS 都放在 connect() 里，TLS 取差值近似
            _record_phase('tls_s', max(0.0, time.perf_counter() - started - self._tcp_s))
        _mark_stage('tls')


class _TimedHTTPConnectionPool(HTTPConnectionPool):
    ConnectionCls = _TimedHTTPConnection


class _TimedHTTPSConnectionPool(HTTPSConnectionPool):
    ConnectionCls = _TimedHTTPSConnection


class _TimedAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        classes = dict(self.poolmanager.pool_classes_by_scheme)
        classes.update({'http': _TimedHTTPConnectionPool, 'https': _TimedHTTPSConnectionPool})
        self.poolmanager.pool_classes_by_scheme = classes


def _new_session():
    """新建回源用的 Session，挂上计时适配器。

    独立成模块级函数，测试用它替换上游（相当于替换 requests.request）。
    """
    session = requests.Session()
    adapter = _TimedAdapter()
    session.mount('https://', adapter)
    session.mount('http://', adapter)
    return session


def _session_request(**kwargs):
    """每个请求一个 Session（与 requests.request 一致，不复用连接）。

    返回 (response, session, 到响应头的耗时)，调用方负责关闭 session。
    """
    session = _new_session()
    started = time.perf_counter()
    try:
        resp = session.request(**kwargs)
    except Exception:
        _close_quietly(session)
        raise
    return resp, session, time.perf_counter() - started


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
        # 按已完成的阶段判断卡在哪一步；只看异常类型会把
        # “等响应头被 reset”误记成“连不上”。
        if isinstance(e, ConnectionError):
            stage = _error_stage(e)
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
