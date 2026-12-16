# -*- coding: utf-8 -*-
"""容器内的假上游（HTTPS），按 Host 分流。

- `hunshcn.github.io`：提供 `app/main.py` import 阶段要的首页与 favicon，
  让容器不需要真实出网就能起来；
- `github.com`：返回 404 + 约 5.5KB 响应头（13 个 X-GitHub-* 加一个 4KB 的
  Set-Cookie），复现 #2478 的现场——4k 缓冲下 nginx 会吞掉真实状态码；
- `raw.githubusercontent.com`：读完请求后永不响应，占住 uWSGI worker，
  用来把 listen 队列打满；
- 路径里含 `echo`：回显收到的 path 与 Host / X-Client-Probe，供接口断言检查上游收到了什么；
- 路径里含 `redirect`：回 302 指回 github.com，供接口断言检查 Location 改写；
- 路径里含 `trickle`：先发头，再每 `TRICKLE_INTERVAL` 秒发 1 字节（默认 30s），
  用来验 §4.1 的速率下限（读超时抓不到这种涓流）；
- 路径里含 `big`：按 `ORIGIN_BIG_BYTES`（默认 826MB）流式发大响应，
  用来验 G5 内存与 fd 不随 body 大小增长；
- 路径里含 `fast`：延迟 `ORIGIN_FAST_DELAY`（默认 0.3s，≈生产 p50）后返回 200，
  用来验 S4 持续 QPS。

只依赖标准库；证书由 scripts/container_check.py 生成并挂到 /certs。
"""

# Standard Library
import http.server
import os
import ssl
import sys
import time

BIG_COOKIE = "x" * 4000
DELAY = float(os.environ.get("ORIGIN_DELAY", "15"))
TRICKLE_INTERVAL = float(os.environ.get("TRICKLE_INTERVAL", "30"))
FAST_DELAY = float(os.environ.get("ORIGIN_FAST_DELAY", "0.3"))
TRICKLE_LENGTH = int(os.environ.get("TRICKLE_LENGTH", "1000000"))
BIG_BYTES = int(os.environ.get("ORIGIN_BIG_BYTES", str(826 * 1024 * 1024)))


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # 不刷日志
        pass

    def do_GET(self):
        host = (self.headers.get("Host") or "").split(":")[0]

        if host == "hunshcn.github.io":
            if self.path.endswith("favicon.ico"):
                body = b"\x00\x01favicon"
                ctype = "image/vnd.microsoft.icon"
            else:
                body = b"<html><body>gh-proxy index</body></html>"
                ctype = "text/html; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if host == "raw.githubusercontent.com":
            # 慢但有限：到点必须响应，否则「无 502/500/504」会被"永不回答"空过
            time.sleep(DELAY)
            body = b"slow-ok"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if "fast" in self.path:
            time.sleep(FAST_DELAY)
            body = b"ok"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if "trickle" in self.path:
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(TRICKLE_LENGTH))
            self.end_headers()
            sent = 0
            try:
                while sent < TRICKLE_LENGTH:
                    self.wfile.write(b"x")
                    self.wfile.flush()
                    sent += 1
                    time.sleep(TRICKLE_INTERVAL)
            except (BrokenPipeError, ConnectionResetError):
                return
            return

        if "big" in self.path:
            chunk = b"x" * (1024 * 1024)
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(BIG_BYTES))
            self.end_headers()
            sent = 0
            try:
                while sent < BIG_BYTES:
                    n = min(len(chunk), BIG_BYTES - sent)
                    self.wfile.write(chunk[:n])
                    sent += n
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                return
            return

        if "echo" in self.path:
            import json as _json
            payload = _json.dumps({
                "path": self.path,
                "host": self.headers.get("Host"),
                "probe": self.headers.get("X-Client-Probe"),
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        if "redirect" in self.path:
            self.send_response(302)
            self.send_header("Location",
                             "https://github.com/octocat/Hello-World/raw/master/README")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        body = b"Not Found"
        self.send_response(404)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for index in range(13):
            self.send_header(f"X-GitHub-{index}", "y" * 100)
        self.send_header("Set-Cookie", "big=" + BIG_COOKIE)
        self.end_headers()
        self.wfile.write(body)


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 512


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 443
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain("/certs/server.pem", "/certs/server.key")
    httpd = Server(("127.0.0.1", port), Handler)
    httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
