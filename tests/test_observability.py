# -*- coding: utf-8 -*-
"""gh-proxy 可观测性（O1/O2）回归用例。

运行：python3 -m unittest discover -s tests -v
"""
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout

import requests
from urllib3.exceptions import ProtocolError


class _FakeAsset(object):
    text = '<html>ok</html>'
    content = b'icon'


# main.py 导入时会拉取 favicon，测试环境屏蔽网络
requests.get = lambda *args, **kwargs: _FakeAsset()

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'app'))
import main  # noqa: E402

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


class ObservabilityTest(unittest.TestCase):
    def setUp(self):
        self.client = main.app.test_client()
        self._orig_request = main.requests.request
        self.fake = None
        self.upstream_headers = None
        main.requests.request = self._fake_request

    def tearDown(self):
        main.requests.request = self._orig_request

    def _fake_request(self, **kwargs):
        self.upstream_headers = kwargs.get('headers')
        return self.fake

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

    def test_request_id_is_forwarded_and_echoed(self):
        self.fake = FakeResp([b'abc'], content_length=3)
        resp, _, _, recs = self._call(headers={'X-Request-Id': 'client-rid-123'})
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['rid'], 'client-rid-123')
        self.assertEqual(resp.headers['X-Request-Id'], 'client-rid-123')
        self.assertEqual(self.upstream_headers['X-Request-Id'], 'client-rid-123')

    def test_invalid_request_id_is_replaced(self):
        self.fake = FakeResp([b'abc'], content_length=3)
        resp, _, _, recs = self._call(headers={'X-Request-Id': 'bad rid!'})
        self.assertEqual(len(recs), 1)
        self.assertNotEqual(recs[0]['rid'], 'bad rid!')
        self.assertEqual(len(recs[0]['rid']), 32)
        self.assertEqual(resp.headers['X-Request-Id'], recs[0]['rid'])

    # ---- O2 ----

    def test_invalid_input_is_logged(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            resp = self.client.get('/github.com/owner')
        recs = self._records(buf)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['outcome'], 'invalid_input')

    def test_normal_stream_is_ok(self):
        self.fake = FakeResp([b'abc'], content_length=3)
        _, body, exc, recs = self._call()
        self.assertIsNone(exc)
        self.assertEqual(body, b'abc')
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['outcome'], 'ok')
        self.assertEqual(recs[0]['bytes_sent'], 3)
        self.assertFalse(recs[0]['truncated'])

    def test_short_body_is_truncated(self):
        self.fake = FakeResp([b'abc'], content_length=10)
        _, _, _, recs = self._call()
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['outcome'], 'upstream_truncated')
        self.assertEqual(recs[0]['bytes_sent'], 3)
        self.assertEqual(recs[0]['content_length'], 10)
        self.assertTrue(recs[0]['truncated'])

    def test_upstream_reset_is_classified(self):
        self.fake = FakeResp([b'abc'], content_length=10, error=ProtocolError('boom'))
        _, _, exc, recs = self._call()
        self.assertIsNotNone(exc)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['outcome'], 'upstream_reset')
        self.assertTrue(self.fake.closed)

    def test_head_is_logged_once_without_body(self):
        self.fake = FakeResp([b'abc'], content_length=3)
        _, _, _, recs = self._call(method='head')
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['outcome'], 'ok')
        self.assertEqual(recs[0]['status'], 200)
        self.assertEqual(recs[0]['bytes_sent'], 0)
        self.assertEqual(recs[0]['content_length'], 3)
        self.assertTrue(self.fake.closed)

    def test_upstream_304_is_logged_once(self):
        self.fake = FakeResp([], status=304, headers={'ETag': '"x"'})
        resp, _, _, recs = self._call()
        self.assertEqual(resp.status_code, 304)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['status'], 304)
        self.assertEqual(recs[0]['bytes_sent'], 0)
        self.assertTrue(self.fake.closed)

    def test_upstream_204_is_logged_once(self):
        self.fake = FakeResp([], status=204)
        resp, _, _, recs = self._call()
        self.assertEqual(resp.status_code, 204)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['bytes_sent'], 0)
        self.assertTrue(self.fake.closed)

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

    def test_invalid_content_length_does_not_fail(self):
        self.fake = FakeResp([b'abc'], headers={'Content-Length': 'abc'})
        _, body, exc, recs = self._call()
        self.assertIsNone(exc)
        self.assertEqual(body, b'abc')
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['outcome'], 'ok')
        self.assertIsNone(recs[0]['content_length'])

    def test_error_response_is_still_logged(self):
        self.fake = FakeResp([b'abc'], content_length=3, headers={'X-Bad': 'a\nb'})
        resp, _, _, recs = self._call()
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['status'], 500)
        self.assertEqual(recs[0]['outcome'], 'upstream_error')

    def test_log_line_is_ascii_safe(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            main._write_access_log({'rid': 'r', 'path': '/\u4e0b\u8f7d/x.zip'})
        line = buf.getvalue().strip()
        self.assertTrue(line.isascii())
        self.assertEqual(json.loads(line)['path'], '/\u4e0b\u8f7d/x.zip')


if __name__ == '__main__':
    unittest.main()
