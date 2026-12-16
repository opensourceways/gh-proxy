# -*- coding: utf-8 -*-
"""gh-proxy 可观测性（O1/O2/O3）回归用例。

运行：python3 -m unittest discover -s tests -v
"""
import io
import json
import socket
import unittest
from contextlib import redirect_stdout

import requests
from http.client import RemoteDisconnected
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

    def request(self, **kwargs):
        return self.resp

    def close(self):
        self.closed = True


class ObservabilityTest(unittest.TestCase):
    def setUp(self):
        self.client = main.app.test_client()
        self._orig_session_request = main._session_request
        self.fake = None
        self.session = None
        self.upstream_headers = None
        main._session_request = self._fake_session_request

    def tearDown(self):
        main._session_request = self._orig_session_request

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
        self.assertEqual(
            set(recs[0]['phases']),
            {'connect_ms', 'tls_ms', 'ttfb_ms', 'transfer_ms'})
        self.assertTrue(self.session.closed)

    def test_collect_phases_subtracts_connect_and_tls(self):
        main._phase_local.phases = {'connect_s': 0.010, 'tls_s': 0.020}
        phases = main._collect_phases(0.100)
        self.assertEqual(phases, {'connect_ms': 10.0, 'tls_ms': 20.0, 'ttfb_ms': 70.0})

    def test_collect_phases_without_connection_is_all_ttfb(self):
        main._phase_local.phases = {}
        phases = main._collect_phases(0.050)
        self.assertEqual(phases, {'connect_ms': 0.0, 'tls_ms': 0.0, 'ttfb_ms': 50.0})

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
            main._record_phase('connect_s', 0.01)
            main._record_phase('tls_s', 0.02)
            main._mark_stage('connect')
            main._mark_stage('tls')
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
        main._reset_phases()
        main._mark_stage('connect')
        main._mark_stage('tls_skipped')
        stage = main._error_stage(requests.ConnectionError(ConnectionResetError(104, 'reset')))
        self.assertEqual(stage, 'header')

    # 性质：S6-03 outcome、error_stage、errno 由失败阶段与异常链决定，http 上游不误标为 tls
    def test_second_hop_failure_does_not_reuse_first_hop_phases(self):
        calls = {'n': 0}

        def fake(**kwargs):
            calls['n'] += 1
            if calls['n'] == 1:
                main._record_phase('connect_s', 0.01)
                main._mark_stage('connect')
                main._mark_stage('tls')
                return (FakeResp([], status=302, headers={
                    'Location': 'https://codeload.github.com/o/r/tar.gz/x'}),
                    FakeSession(None), 0.05)
            main._mark_stage('connect')
            main._mark_stage('tls')
            raise requests.ConnectionError(ConnectionResetError(104, 'reset'))
        main._session_request = fake
        resp, _, _, recs = self._call()
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(calls['n'], 2)
        self.assertEqual(recs[0]['hops'], 1)
        self.assertEqual(recs[0]['outcome'], 'upstream_header_error')
        # 第一跳的 ttfb 不能出现在第二跳的失败日志里
        self.assertNotIn('ttfb_ms', recs[0]['phases'])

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
        self.assertEqual(set(recs[0]['phases']), {'connect_ms', 'tls_ms', 'ttfb_ms'})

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
    def test_invalid_content_length_does_not_fail(self):
        self.fake = FakeResp([b'abc'], headers={'Content-Length': 'abc'})
        _, body, exc, recs = self._call()
        self.assertIsNone(exc)
        self.assertEqual(body, b'abc')
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['outcome'], 'ok')
        self.assertIsNone(recs[0]['content_length'])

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


class PhaseInstrumentationTest(unittest.TestCase):
    def test_timed_adapter_uses_timed_pools(self):
        adapter = main._TimedAdapter()
        adapter.init_poolmanager(10, 10)
        classes = adapter.poolmanager.pool_classes_by_scheme
        self.assertIs(classes['http'], main._TimedHTTPConnectionPool)
        self.assertIs(classes['https'], main._TimedHTTPSConnectionPool)

    def test_connect_and_ttfb_against_local_server(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import threading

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
        phases = main._collect_phases(header_s)
        self.assertGreater(phases['connect_ms'], 0)
        self.assertEqual(phases['tls_ms'], 0)
        self.assertGreaterEqual(phases['ttfb_ms'], 0)


if __name__ == '__main__':
    unittest.main()
