# -*- coding: utf-8 -*-
"""gh-proxy 可观测性（O1/O2/O3）回归用例。

运行：python3 -m unittest discover -s tests -v
"""
import io
import json
import os
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout

import requests
from http.client import RemoteDisconnected
from requests.adapters import HTTPAdapter
from urllib3.exceptions import ProtocolError


class _FakeAsset(object):
    text = '<html>ok</html>'
    content = b'icon'


# main.py 导入时会拉取 favicon，测试环境屏蔽网络。
# 导入方式必须与 conftest 一致（from app import main）：scripts/mutation_check.py
# 以改坏后的目录为 cwd 跑用例，靠相对 cwd 的 `app` 包才能导到改坏版本；
# 若按 __file__ 把仓库的 app/ 塞进 sys.path，改坏验证会静默失效。
requests.get = lambda *args, **kwargs: _FakeAsset()

from app import main  # noqa: E402  pylint: disable=wrong-import-position

main.app.config['PROPAGATE_EXCEPTIONS'] = False

PATH = '/github.com/owner/repo/archive/x.zip'
URL = 'https://github.com/owner/repo/archive/x.zip'


class FakeRaw(object):
    def __init__(self, chunks, error=None):
        self.chunks = chunks
        self.error = error

    def stream(self, amt, decode_content=False):
        for chunk in self.chunks:
            yield chunk
        if self.error is not None:
            raise self.error


class FakeResp(object):
    def __init__(self, chunks, content_length=None, status=200, headers=None, error=None):
        self.raw = FakeRaw(chunks, error)
        self.status_code = status
        self.headers = dict(headers or {})
        if content_length is not None:
            self.headers['Content-Length'] = str(content_length)
        self.closed = False
        self._content_consumed = False
        self._content = b''

    def close(self):
        self.closed = True


class FakeSession(object):
    def __init__(self, resp):
        self.resp = resp
        self.closed = False
        # 测试替身不经过 urllib3，没有握手时间戳
        self.ghp_ssl_ctx = None

    def request(self, **kwargs):
        return self.resp

    def close(self):
        self.closed = True


class _Ctx(object):
    """带握手时间戳的替身，模拟 _TimedSSLContext 被调用之后的样子。"""

    def __init__(self, tls_started, tls_ended):
        self.tls_started = tls_started
        self.tls_ended = tls_ended


class _TimingStateMixin(object):
    """计时钩子的自检结论与线程局部状态是进程级的，用例前后要复原。"""

    def _save_timing_state(self):
        self._saved = (main._timing_hooks_active, main._hooks_warned,
                       getattr(main._phase_local, 'ctx', 'unset'),
                       getattr(main._phase_local, 'started', 'unset'))
        main._timing_hooks_active = None
        main._hooks_warned = False
        main._reset_phases()

    def _restore_timing_state(self):
        hooks, warned, ctx, started = self._saved
        main._timing_hooks_active = hooks
        main._hooks_warned = warned
        if ctx == 'unset':
            del main._phase_local.ctx
        else:
            main._phase_local.ctx = ctx
        if started == 'unset':
            del main._phase_local.started
        else:
            main._phase_local.started = started


class ObservabilityTest(_TimingStateMixin, unittest.TestCase):
    def setUp(self):
        self.client = main.app.test_client()
        self._orig_session_request = main._session_request
        self.fake = None
        self.session = None
        self.upstream_headers = None
        main._session_request = self._fake_session_request
        self._save_timing_state()

    def tearDown(self):
        main._session_request = self._orig_session_request
        self._restore_timing_state()

    def _fake_session_request(self, **kwargs):
        self.upstream_headers = kwargs.get('headers')
        self.session = FakeSession(self.fake)
        return self.fake, self.session, 0.001

    @staticmethod
    def _records(buf):
        return [json.loads(line) for line in buf.getvalue().splitlines() if line.startswith('{')]

    def _call(self, method='get', headers=None):
        buf = io.StringIO()
        resp, body, exc = None, None, None
        with redirect_stdout(buf):
            try:
                resp = getattr(self.client, method)(PATH, headers=headers or {})
                body = resp.get_data()
            except Exception as e:  # 例如读取响应体时上游重置
                exc = e
        return resp, body, exc, self._records(buf)

    def _open_stream(self):
        with main.app.test_request_context(PATH):
            main._init_request_context()
            return main.proxy(URL)

    # ---- O1 ----

    # 性质：S6-01 合法 rid 原样透传并回显，非法或缺失则换成新 id
    def test_request_id_is_forwarded_and_echoed(self):
        self.fake = FakeResp([b'abc'], content_length=3)
        resp, _, _, recs = self._call(headers={'X-Request-Id': 'client-rid-123'})
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['rid'], 'client-rid-123')
        self.assertEqual(resp.headers['X-Request-Id'], 'client-rid-123')
        self.assertEqual(self.upstream_headers['X-Request-Id'], 'client-rid-123')

    # 性质：S6-01 合法 rid 原样透传并回显，非法或缺失则换成新 id
    def test_invalid_request_id_is_replaced(self):
        self.fake = FakeResp([b'abc'], content_length=3)
        resp, _, _, recs = self._call(headers={'X-Request-Id': 'bad rid!'})
        self.assertEqual(len(recs), 1)
        self.assertNotEqual(recs[0]['rid'], 'bad rid!')
        self.assertEqual(len(recs[0]['rid']), 32)
        self.assertEqual(resp.headers['X-Request-Id'], recs[0]['rid'])

    # ---- O2 ----

    # 性质：S6-02 每个请求恰好写一行访问日志
    def test_invalid_input_is_logged(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            resp = self.client.get('/github.com/owner')
        recs = self._records(buf)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['outcome'], 'invalid_input')

    # 性质：S6-02 每个请求恰好写一行访问日志
    def test_normal_stream_is_ok(self):
        self.fake = FakeResp([b'abc'], content_length=3)
        _, body, exc, recs = self._call()
        self.assertIsNone(exc)
        self.assertEqual(body, b'abc')
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['outcome'], 'ok')
        self.assertEqual(recs[0]['bytes_sent'], 3)
        self.assertFalse(recs[0]['truncated'])
        # 上游是测试替身，没有握手时间戳：只记能测到的两段
        self.assertEqual(set(recs[0]['phases']), {'ttfb_ms', 'transfer_ms'})
        self.assertTrue(self.session.closed)

    def test_collect_phases_subtracts_connect_and_handshake(self):
        # 时间戳是相对请求起点（started）的绝对时刻：建连 10ms，握手 20ms，响应头 100ms
        main._phase_local.ctx = _Ctx(0.010, 0.030)
        main._phase_local.started = 0.0
        phases = main._collect_phases(0.100)
        self.assertEqual(phases, {'connect_ms': 10.0, 'tls_ms': 20.0, 'ttfb_ms': 70.0})

    def test_collect_phases_without_handshake_marks_is_all_ttfb(self):
        main._reset_phases()
        phases = main._collect_phases(0.050)
        self.assertEqual(phases, {'ttfb_ms': 50.0})

    def test_four_phases_when_handshake_marks_exist(self):
        def fake(**kwargs):
            main._phase_local.ctx = _Ctx(0.010, 0.030)
            main._phase_local.started = 0.0
            self.session = FakeSession(self.fake)
            return self.fake, self.session, 0.100
        main._session_request = fake
        self.fake = FakeResp([b'abc'], content_length=3)
        _, _, _, recs = self._call()
        phases = recs[0]['phases']
        self.assertEqual(set(phases), {'connect_ms', 'tls_ms', 'ttfb_ms', 'transfer_ms'})
        self.assertEqual((phases['connect_ms'], phases['tls_ms'], phases['ttfb_ms']), (10.0, 20.0, 70.0))
        self.assertGreaterEqual(phases['transfer_ms'], 0.0)

    # 性质：S6-02 每个请求恰好写一行访问日志
    def test_short_body_is_truncated(self):
        self.fake = FakeResp([b'abc'], content_length=10)
        _, _, _, recs = self._call()
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['outcome'], 'upstream_truncated')
        self.assertEqual(recs[0]['bytes_sent'], 3)
        self.assertEqual(recs[0]['content_length'], 10)
        self.assertTrue(recs[0]['truncated'])

    # 性质：S6-03 outcome、error_stage、errno 由失败阶段与异常链决定，http 上游不误标为 tls
    def test_upstream_reset_is_classified(self):
        self.fake = FakeResp([b'abc'], content_length=10, error=ProtocolError('boom'))
        _, _, exc, recs = self._call()
        self.assertIsNotNone(exc)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['outcome'], 'upstream_reset')
        self.assertEqual(recs[0]['error_stage'], 'body')
        self.assertTrue(self.fake.closed)

    # 性质：S6-03 outcome、error_stage、errno 由失败阶段与异常链决定，http 上游不误标为 tls
    def test_header_stage_error_is_classified_by_stage(self):
        def raise_reset(**kwargs):
            # 握手已完成才失败：等待响应头阶段
            main._phase_local.ctx = _Ctx(0.01, 0.03)
            main._phase_local.started = 0.0
            raise requests.ConnectionError(ConnectionResetError(104, 'Connection reset by peer'))
        main._session_request = raise_reset
        resp, _, _, recs = self._call()
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['outcome'], 'upstream_header_error')
        self.assertEqual(recs[0]['error_stage'], 'header')
        self.assertEqual(recs[0]['error'], 'ConnectionError')
        self.assertEqual(recs[0]['errno'], 104)
        self.assertIn('reset', recs[0]['error_detail'])
        # 响应头没收到，就不能有 ttfb
        self.assertNotIn('ttfb_ms', recs[0]['phases'])
        self.assertIsNotNone(recs[0]['waited_ms'])

    # 性质：S6-03 outcome、error_stage、errno 由失败阶段与异常链决定，http 上游不误标为 tls
    def test_urllib3_multi_arg_wrapper_keeps_errno(self):
        # urllib3 2.x 把真正的错误放在 args[1]：
        # ProtocolError('Connection aborted.', ConnectionResetError(104, ...))
        proto = ProtocolError('Connection aborted.', ConnectionResetError(104, 'Connection reset by peer'))
        errno, detail = main._exc_errno(requests.ConnectionError(proto))
        self.assertEqual(errno, 104)
        self.assertIn('reset', detail)

    # 性质：S6-03 outcome、error_stage、errno 由失败阶段与异常链决定，http 上游不误标为 tls
    def test_non_oserror_innermost_still_has_detail(self):
        # 对端未发响应就关闭连接时，最内层是 urllib3 的 RemoteDisconnected，
        # 它没有 errno；此时仍要记下类型与描述，否则日志只剩 ConnectionError。
        proto = ProtocolError(
            'Connection aborted.',
            RemoteDisconnected('Remote end closed connection without response'))
        errno, detail = main._exc_errno(requests.ConnectionError(proto))
        self.assertIsNone(errno)
        self.assertIn('RemoteDisconnected', detail)
        self.assertIn('Remote end closed', detail)

    # 性质：S2-09 上游不可达时返回代理失败码，且不回显客户端凭据
    def test_error_detail_in_log_is_redacted(self):
        # 最内层不是 OSError 时 error_detail 退化成「类型名: str」；requests 的
        # MaxRetryError 这类异常文本带着完整上游 URL（含 ?token=），不能原样写进 stdout 日志。
        def raise_leaky(**kwargs):
            raise requests.ConnectionError(
                'HTTPSConnectionPool(host=h): Max retries exceeded with url: /a/b?token=SUPERSECRETTOKEN123')
        main._session_request = raise_leaky
        resp, body, _, recs = self._call()
        self.assertEqual(resp.status_code, 500)
        self.assertNotIn('SUPERSECRETTOKEN123', json.dumps(recs))
        self.assertIn('token=', recs[0]['error_detail'])
        self.assertNotIn(b'SUPERSECRETTOKEN123', body)

    # 性质：S6-03 outcome、error_stage、errno 由失败阶段与异常链决定，http 上游不误标为 tls
    def test_dns_error_is_classified_by_errno(self):
        def raise_dns(**kwargs):
            raise requests.ConnectionError(socket.gaierror(-2, 'Name or service not known'))
        main._session_request = raise_dns
        resp, _, _, recs = self._call()
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(recs[0]['outcome'], 'upstream_dns_error')
        self.assertEqual(recs[0]['error_stage'], 'dns')
        self.assertEqual(recs[0]['errno'], -2)

    # 性质：S6-03 outcome、error_stage、errno 由失败阶段与异常链决定，http 上游不误标为 tls
    def test_plain_http_header_error_is_not_classified_as_tls(self):
        # http 上游不握手，没有时间戳：不猜阶段，记 unknown，但绝不是 tls
        main._reset_phases()
        stage = main._error_stage(requests.ConnectionError(ConnectionResetError(104, 'reset')))
        self.assertEqual(stage, 'unknown')
        self.assertEqual(main._UPSTREAM_OUTCOME[stage], 'upstream_error')

    # 性质：S6-03 outcome、error_stage、errno 由失败阶段与异常链决定，http 上游不误标为 tls
    def test_handshake_boundaries_pick_connect_tls_header(self):
        err = requests.ConnectionError(ConnectionResetError(104, 'reset'))
        main._phase_local.ctx = _Ctx(None, None)  # 握手都没进入：建连失败
        self.assertEqual(main._error_stage(err), 'connect')
        main._phase_local.ctx = _Ctx(0.01, None)  # 进入握手但没有完成
        self.assertEqual(main._error_stage(err), 'tls')
        self.assertEqual(main._UPSTREAM_OUTCOME['tls'], 'upstream_tls_error')
        main._phase_local.ctx = _Ctx(0.01, 0.03)  # 握手完成后失败
        self.assertEqual(main._error_stage(err), 'header')

    # 性质：S6-03 outcome、error_stage、errno 由失败阶段与异常链决定，http 上游不误标为 tls
    def test_second_hop_failure_does_not_reuse_first_hop_phases(self):
        calls = {'n': 0}

        def fake(**kwargs):
            calls['n'] += 1
            if calls['n'] == 1:
                main._phase_local.ctx = _Ctx(0.01, 0.03)
                main._phase_local.started = 0.0
                return (FakeResp([], status=302, headers={
                    'Location': 'https://codeload.github.com/o/r/tar.gz/x'}),
                    FakeSession(None), 0.05)
            # 第二跳刚开始就失败：proxy() 已在回源前清掉第一跳的握手时间戳，
            # 新 _session_request 只会放入一个新的、还没握手的上下文
            main._reset_phases()
            main._phase_local.ctx = _Ctx(None, None)
            main._phase_local.started = 0.0
            raise requests.ConnectionError(ConnectionResetError(104, 'reset'))
        main._session_request = fake
        resp, _, _, recs = self._call()
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(calls['n'], 2)
        self.assertEqual(recs[0]['hops'], 1)
        self.assertEqual(recs[0]['error_stage'], 'connect')
        self.assertEqual(recs[0]['outcome'], 'upstream_connect_error')
        # 第一跳的建连/握手/ttfb 都不能出现在第二跳的失败日志里
        self.assertEqual(recs[0]['phases'], {})

    # 性质：S6-02 每个请求恰好写一行访问日志
    def test_head_is_logged_once_without_body(self):
        self.fake = FakeResp([b'abc'], content_length=3)
        _, _, _, recs = self._call(method='head')
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['outcome'], 'ok')
        self.assertEqual(recs[0]['status'], 200)
        self.assertEqual(recs[0]['bytes_sent'], 0)
        self.assertEqual(recs[0]['content_length'], 3)
        self.assertTrue(self.fake.closed)
        self.assertTrue(self.session.closed)
        self.assertEqual(set(recs[0]['phases']), {'ttfb_ms'})

    # 性质：S6-02 每个请求恰好写一行访问日志
    def test_upstream_304_is_logged_once(self):
        self.fake = FakeResp([], status=304, headers={'ETag': '"x"'})
        resp, _, _, recs = self._call()
        self.assertEqual(resp.status_code, 304)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['status'], 304)
        self.assertEqual(recs[0]['bytes_sent'], 0)
        self.assertTrue(self.fake.closed)

    # 性质：S6-02 每个请求恰好写一行访问日志
    def test_upstream_204_is_logged_once(self):
        self.fake = FakeResp([], status=204)
        resp, _, _, recs = self._call()
        self.assertEqual(resp.status_code, 204)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['bytes_sent'], 0)
        self.assertTrue(self.fake.closed)

    # 性质：S6-02 每个请求恰好写一行访问日志
    def test_stream_closed_before_first_chunk_is_logged(self):
        self.fake = FakeResp([b'abc'], content_length=3)
        buf = io.StringIO()
        with redirect_stdout(buf):
            resp = self._open_stream()
            resp.close()  # 模拟客户端在首字节前断开
        recs = self._records(buf)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['outcome'], 'client_disconnect')
        self.assertEqual(recs[0]['bytes_sent'], 0)
        self.assertTrue(self.fake.closed)
        self.assertTrue(self.session.closed)

    # 性质：S6-02 每个请求恰好写一行访问日志
    def test_stream_closed_midway_is_logged(self):
        self.fake = FakeResp([b'abc', b'def'], content_length=6)
        buf = io.StringIO()
        with redirect_stdout(buf):
            resp = self._open_stream()
            stream = resp.response
            self.assertEqual(next(stream), b'abc')
            stream.close()
        recs = self._records(buf)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['outcome'], 'client_disconnect')
        self.assertEqual(recs[0]['bytes_sent'], 3)
        self.assertTrue(self.fake.closed)

    # 性质：S6-02 每个请求恰好写一行访问日志
    # 性质：S6-03 outcome、error_stage、errno 由失败阶段与异常链决定，http 上游不误标为 tls
    def test_invalid_content_length_is_an_upstream_header_error(self):
        # 非法的 Content-Length 不能按未知长度放行（会绕过大小上限），按 header 阶段失败处理
        self.fake = FakeResp([b'abc'], headers={'Content-Length': 'abc'})
        resp, body, exc, recs = self._call()
        self.assertIsNone(exc)
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['status'], 500)
        self.assertEqual(recs[0]['outcome'], 'upstream_header_error')
        self.assertEqual(recs[0]['error_stage'], 'header')
        self.assertEqual(recs[0]['error'], 'UpstreamProtocolError')
        self.assertIn('invalid Content-Length', recs[0]['error_detail'])
        self.assertTrue(self.fake.closed)
        self.assertTrue(self.session.closed)

    # 性质：S6-02 每个请求恰好写一行访问日志
    def test_error_response_is_still_logged(self):
        self.fake = FakeResp([b'abc'], content_length=3, headers={'X-Bad': 'a\nb'})
        resp, _, _, recs = self._call()
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['status'], 500)
        self.assertEqual(recs[0]['outcome'], 'upstream_error')
        # Response(...) 构造失败时也要释放上游响应，不能只关 Session
        self.assertTrue(self.fake.closed)
        self.assertTrue(self.session.closed)

    # 性质：S6-02 每个请求恰好写一行访问日志
    def test_log_line_is_ascii_safe(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            main._write_access_log({'rid': 'r', 'path': '/\u4e0b\u8f7d/x.zip'})
        line = buf.getvalue().strip()
        self.assertTrue(line.isascii())
        self.assertEqual(json.loads(line)['path'], '/\u4e0b\u8f7d/x.zip')


def _make_cert(directory):
    """生成一次性自签证书（CN/SAN=localhost），没有 openssl 时返回 None。"""
    if shutil.which('openssl') is None:
        return None
    cert = os.path.join(directory, 'cert.pem')
    key = os.path.join(directory, 'key.pem')
    subprocess.run(
        ['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2',
         '-subj', '/CN=localhost', '-addext', 'subjectAltName=DNS:localhost,IP:127.0.0.1',
         '-keyout', key, '-out', cert],
        check=True, capture_output=True)
    return cert, key


def _local_https_server(cert, key):
    """容器外的本地 HTTPS 上游，只回一个 10 字节的 200。"""
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b'x' * 10
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(('127.0.0.1', 0), Handler)
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(cert, key)
    server.socket = server_ctx.wrap_socket(server.socket, server_side=True)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    return server, worker


class TimingHooksTest(_TimingStateMixin, unittest.TestCase):
    """计时钩子失效时的自检与降级：只丢指标，不影响代理。"""

    def setUp(self):
        self._save_timing_state()

    def tearDown(self):
        self._restore_timing_state()

    def test_working_hooks_are_confirmed_once(self):
        main._check_timing_hooks(_Ctx(0.01, 0.03), URL)
        self.assertTrue(main._timing_hooks_active)

    def test_hook_loss_degrades_phases_and_warns_once(self):
        buf = io.StringIO()
        with redirect_stderr(buf):
            main._check_timing_hooks(_Ctx(None, None), URL)
            main._check_timing_hooks(_Ctx(None, None), URL)  # 结论已定，不再告警
        self.assertFalse(main._timing_hooks_active)
        self.assertEqual(buf.getvalue().count('timing hooks inactive'), 1)
        # 失效后即使有残留的握手时间戳，也只报能测到的段；阶段不猜
        main._phase_local.ctx = _Ctx(0.01, 0.03)
        main._phase_local.started = 0.0
        self.assertEqual(main._collect_phases(0.1), {'ttfb_ms': 100.0})
        stage = main._error_stage(requests.ConnectionError(ConnectionResetError(104, 'reset')))
        self.assertEqual(stage, 'unknown')
        self.assertEqual(main._UPSTREAM_OUTCOME[stage], 'upstream_error')

    def test_http_upstream_and_proxies_do_not_trigger_self_check(self):
        orig = main.requests.utils.get_environ_proxies

        def has_proxy(url, no_proxy=None):
            return {'https': 'http://proxy:3128'}

        try:
            main.requests.utils.get_environ_proxies = has_proxy
            with redirect_stderr(io.StringIO()):
                main._check_timing_hooks(_Ctx(None, None), URL)
            # 经代理：requests 改走 ProxyManager，不经过这个 SSLContext，不能据此判定钩子失效
            self.assertIsNone(main._timing_hooks_active)
        finally:
            main.requests.utils.get_environ_proxies = orig
        with redirect_stderr(io.StringIO()):
            main._check_timing_hooks(_Ctx(None, None), 'http://github.com/x')
        self.assertIsNone(main._timing_hooks_active)  # http 上游不握手，同理

    # 性质：S6-03 outcome、error_stage、errno 由失败阶段与异常链决定，http 上游不误标为 tls
    def test_http_upstream_failure_through_session_request_is_unknown(self):
        # 对端 accept 后立即关闭：TCP 已连上、卡在等响应头。握手从未发生，不能记成 connect
        srv = socket.socket()
        srv.bind(('127.0.0.1', 0))
        srv.listen(1)
        port = srv.getsockname()[1]

        def accept_then_close():
            try:
                conn, _ = srv.accept()
                conn.close()
            except OSError:
                pass

        thread = threading.Thread(target=accept_then_close)
        thread.daemon = True
        thread.start()
        main._reset_phases()
        try:
            with self.assertRaises(requests.ConnectionError) as cm:
                main._session_request(method='GET', url='http://127.0.0.1:%d/x' % port, timeout=5)
        finally:
            thread.join(timeout=5)
            srv.close()
        self.assertIsNone(main._phase_local.ctx)
        self.assertEqual(main._error_stage(cm.exception), 'unknown')

    # 性质：S6-03 outcome、error_stage、errno 由失败阶段与异常链决定，http 上游不误标为 tls
    def test_proxied_request_does_not_record_handshake_context(self):
        class Session(object):
            ghp_ssl_ctx = _Ctx(None, None)

            def request(self, **kwargs):
                raise requests.ConnectionError(ConnectionRefusedError(111, 'refused'))

            def close(self):
                pass

        orig_new_session = main._new_session
        main._new_session = lambda: Session()
        saved = {k: os.environ.get(k) for k in
                 ('HTTP_PROXY', 'http_proxy', 'HTTPS_PROXY', 'https_proxy', 'ALL_PROXY', 'all_proxy')}
        try:
            for key in saved:
                os.environ.pop(key, None)
            main._reset_phases()
            with self.assertRaises(requests.ConnectionError) as cm:
                main._session_request(method='GET', url=URL, timeout=5)
            self.assertIs(main._phase_local.ctx, Session.ghp_ssl_ctx)
            self.assertEqual(main._error_stage(cm.exception), 'connect')

            os.environ['HTTPS_PROXY'] = 'http://proxy:3128'
            main._reset_phases()
            with self.assertRaises(requests.ConnectionError) as cm:
                main._session_request(method='GET', url=URL, timeout=5)
            self.assertIsNone(main._phase_local.ctx)
            self.assertEqual(main._error_stage(cm.exception), 'unknown')
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            main._new_session = orig_new_session

    def test_self_check_error_counts_as_inactive(self):
        def boom(url, no_proxy=None):
            raise RuntimeError('proxy env parse failed')

        orig = main.requests.utils.get_environ_proxies
        main.requests.utils.get_environ_proxies = boom
        buf = io.StringIO()
        try:
            with redirect_stderr(buf):
                main._check_timing_hooks(_Ctx(0.01, 0.03), URL)
        finally:
            main.requests.utils.get_environ_proxies = orig
        self.assertFalse(main._timing_hooks_active)
        self.assertIn('timing hooks inactive', buf.getvalue())

    def test_timing_adapter_failure_keeps_default_session(self):
        def broken(*args, **kwargs):
            raise TypeError('ssl_context not accepted')

        orig = main._TimedSSLContext
        main._TimedSSLContext = broken
        buf = io.StringIO()
        try:
            with redirect_stderr(buf):
                session = main._new_session()
        finally:
            main._TimedSSLContext = orig
        try:
            self.assertIsNone(session.ghp_ssl_ctx)
            adapter = session.get_adapter('https://github.com/x')
            self.assertIsInstance(adapter, HTTPAdapter)
            self.assertNotIsInstance(adapter, main._TimedAdapter)
            # 失效后请求照常发出，阶段记 unknown 而不是崩溃
            main._reset_phases()
            self.assertEqual(main._error_stage(requests.ConnectionError()), 'unknown')
        finally:
            session.close()
        self.assertIn('timing disabled', buf.getvalue())


class PhaseInstrumentationTest(_TimingStateMixin, unittest.TestCase):
    def setUp(self):
        self._save_timing_state()

    def tearDown(self):
        self._restore_timing_state()

    def test_timed_adapter_hands_ssl_context_to_urllib3(self):
        session = main._new_session()
        try:
            ctx = session.ghp_ssl_ctx
            self.assertIsInstance(ctx, ssl.SSLContext)
            # 校验与 requests 默认一致：校验证书 + 校验主机名，CA 来自 certifi
            self.assertTrue(ctx.check_hostname)
            self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
            self.assertTrue(ctx.get_ca_certs())
            adapter = session.get_adapter('https://github.com/x')
            self.assertIsInstance(adapter, main._TimedAdapter)
            self.assertIs(adapter.poolmanager.connection_pool_kw['ssl_context'], ctx)
            # urllib3 自己的连接类原样保留，没有被替换
            from urllib3.connectionpool import HTTPSConnectionPool
            self.assertIs(adapter.poolmanager.pool_classes_by_scheme['https'], HTTPSConnectionPool)
            self.assertNotIsInstance(session.get_adapter('http://github.com/x'), main._TimedAdapter)
        finally:
            session.close()

    def test_wrap_socket_records_handshake_and_passes_through(self):
        import time
        tmp = tempfile.mkdtemp()
        try:
            made = _make_cert(tmp)
            if made is None:
                self.skipTest('openssl not available')
            cert, key = made
            server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server_ctx.load_cert_chain(cert, key)
            client_ctx = main._TimedSSLContext(ssl.PROTOCOL_TLS_CLIENT)
            client_ctx.load_verify_locations(cert)
            a, b = socket.socketpair()
            done = {}

            def serve():
                try:
                    with server_ctx.wrap_socket(b, server_side=True) as peer:
                        peer.recv(1)
                        done['ok'] = True
                except Exception as e:  # pragma: no cover - 握手失败时诊断
                    done['err'] = e

            worker = threading.Thread(target=serve)
            worker.start()
            try:
                t0 = time.perf_counter()
                with client_ctx.wrap_socket(a, server_hostname='localhost') as sock:
                    t1 = time.perf_counter()
                    self.assertIsInstance(sock, ssl.SSLSocket)
                    sock.sendall(b'x')
            finally:
                worker.join(5)
            self.assertTrue(done.get('ok'), done)
            self.assertGreaterEqual(client_ctx.tls_started, t0)
            self.assertLessEqual(client_ctx.tls_started, t1)
            self.assertGreaterEqual(client_ctx.tls_ended, client_ctx.tls_started)
            self.assertLessEqual(client_ctx.tls_ended, t1)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_failed_handshake_leaves_no_end_mark(self):
        a, b = socket.socketpair()
        try:
            b.close()  # 对端在握手前就关闭
            ctx = main._TimedSSLContext(ssl.PROTOCOL_TLS_CLIENT)
            with self.assertRaises((ssl.SSLError, OSError)):
                ctx.wrap_socket(a, server_hostname='localhost')
            self.assertIsNotNone(ctx.tls_started)
            self.assertIsNone(ctx.tls_ended)
        finally:
            a.close()

    def test_connect_and_ttfb_against_local_server(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = b'x' * 10
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = HTTPServer(('127.0.0.1', 0), Handler)
        worker = threading.Thread(target=server.handle_request)
        worker.start()
        main._reset_phases()
        try:
            resp, session, header_s = main._session_request(
                method='GET',
                url='http://127.0.0.1:%d/x' % server.server_port,
                stream=True,
                proxies={'http': None, 'https': None},
            )
            try:
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.content, b'x' * 10)
            finally:
                resp.close()
                session.close()
        finally:
            worker.join(5)
            server.server_close()
        # 明文 HTTP 不握手：没有 connect/tls 拆分，到响应头的耗时全部计入 ttfb
        phases = main._collect_phases(header_s)
        self.assertEqual(set(phases), {'ttfb_ms'})
        self.assertAlmostEqual(phases['ttfb_ms'], round(header_s * 1000, 1), places=1)

    def test_connect_refused_is_classified_as_connect(self):
        main._reset_phases()
        with self.assertRaises(requests.exceptions.ConnectionError) as caught:
            main._session_request(
                method='GET', url='https://127.0.0.1:1/x', stream=True, proxies={'https': None})
        self.assertEqual(main._error_stage(caught.exception), 'connect')
        ctx = main._phase_local.ctx
        self.assertIsNotNone(ctx)
        self.assertIsNone(ctx.tls_started)  # 没走到握手

    def test_https_upstream_handshake_marks_flow_through_urllib3(self):
        tmp = tempfile.mkdtemp()
        server = None
        try:
            made = _make_cert(tmp)
            if made is None:
                self.skipTest('openssl not available')
            cert, key = made
            server, _worker = _local_https_server(cert, key)
            main._reset_phases()
            resp, session, header_s = main._session_request(
                method='GET',
                url='https://localhost:%d/x' % server.server_port,
                stream=True,
                verify=cert,
                proxies={'https': None},
            )
            try:
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.content, b'x' * 10)
            finally:
                resp.close()
                session.close()
            ctx = main._phase_local.ctx
            # 真实 urllib3 握手确实经过 wrap_socket，两个时间戳都有
            self.assertIsNotNone(ctx.tls_ended)
            phases = main._collect_phases(header_s)
            self.assertGreater(phases['connect_ms'], 0.0)
            self.assertGreater(phases['tls_ms'], 0.0)
            self.assertGreaterEqual(phases['ttfb_ms'], 0.0)
            # 三段之和 = 发出请求到收到响应头的总耗时
            total = phases['connect_ms'] + phases['tls_ms'] + phases['ttfb_ms']
            self.assertAlmostEqual(total, round(header_s * 1000, 1), delta=0.5)
            self.assertIsNot(main._timing_hooks_active, False)
        finally:
            if server is not None:
                server.shutdown()
                server.server_close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_bad_certificate_is_classified_as_tls(self):
        tmp = tempfile.mkdtemp()
        server = None
        try:
            made = _make_cert(tmp)
            if made is None:
                self.skipTest('openssl not available')
            cert, key = made
            server, _worker = _local_https_server(cert, key)
            main._reset_phases()
            # 不传 verify：按 certifi 校验，自签证书被拒绝，握手失败
            with self.assertRaises(requests.exceptions.SSLError) as caught:
                main._session_request(
                    method='GET',
                    url='https://localhost:%d/x' % server.server_port,
                    stream=True,
                    proxies={'https': None},
                )
            self.assertEqual(main._error_stage(caught.exception), 'tls')
            phases = main._collect_phases()
            self.assertIn('connect_ms', phases)
            self.assertNotIn('tls_ms', phases)  # 握手没有完成
        finally:
            if server is not None:
                server.shutdown()
                server.server_close()
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
