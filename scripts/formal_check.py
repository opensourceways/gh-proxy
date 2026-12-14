# -*- coding: utf-8 -*-
"""形式化检查：透传不变式 4 条 + 上游不可达 1 条，有界枚举 + 三态结论 + STALE 检测。

    python scripts/formal_check.py                  # 跑全部 5 条
    python scripts/formal_check.py --deadline 30    # 改单次枚举时限

三态与退出码（设计 D4）：

| 结论 | 退出码 |
|---|---|
| violation（找到反例） | 1 |
| stale（模型与代码不同步） | 2 |
| 界限内通过 | 0 |
| 无结论（超时没跑完） | 0，但打印告警 |
| config-error（规约与脚本不一致） | 3 |

规约在 `formal/specs.md`：读 `被建模文件` / `blob` 做 STALE 比对，核对性质编号
与本脚本实现的编号一致，然后跑两个阶段：

- 第一阶段（透传族）：9 状态码 × 64 头子集 × 5 种 body = 2880 组合；
- 第二阶段（上游不可达族）：2 种失败形态 × 3 条路径 × 2 种 token 形态 = 12 组合，
  异常用真实 `requests` 打本地不可达 / 静默端点取得，类型与文本都不造假。

两个实现要点：

1. `app/main.py` 在 import 阶段会 `requests.get` 拉首页与 favicon，这里与
   `tests/conftest.py` 一样先桩掉再导入。
2. 上游替身要打在 `ghproxy.requests.request` 上，而 `ghproxy.requests` 与
   `requests` 是同一个模块对象——补丁会波及本脚本自己发往本地服务的请求。
   因此先保存 `_original_request`，出站请求只用它。
"""

# Standard Library
import argparse
import logging
import os
import pathlib
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

# Third Party Libraries
import requests
from werkzeug.serving import make_server

REPO = Path(__file__).resolve().parents[1]
SPECS = REPO / "formal" / "specs.md"

# ---- 第一阶段：透传族（与 formal/specs.md 的「共用设定」一致） ----
STATUSES = (200, 206, 301, 302, 401, 403, 404, 500, 502)
OPTIONAL_HEADERS = {
    "Content-Type": "text/plain; charset=utf-8",
    "Set-Cookie": "big=" + "x" * 4000,
    "X-From": "upstream",
    "ETag": '"abc123"',
    "Cache-Control": "no-cache",
    "WWW-Authenticate": 'Basic realm="GitHub"',
}
BODIES = (0, 1, 8, 4096, 65536)
CLIENT_HEADERS = {
    "X-Client-Probe": "formal-check",
    "Accept": "*/*",
    "User-Agent": "formal-check/1",
    "Accept-Encoding": "identity",
}
PATH = "/github.com/octocat/Hello-World/archive/master.zip"

# ---- 第二阶段：上游不可达族 ----
FAILURE_PATHS = (
    "/github.com/octocat/Hello-World/archive/master.zip",
    "/https://raw.githubusercontent.com/octocat/Hello-World/master/README",
    "/github.com/octocat/Hello-World/info/refs?service=git-upload-pack",
)
FAILURE_KINDS = ("ConnectionError", "ReadTimeout")
TOKEN = "token=abc123"
TOKEN_VALUE = "abc123"

PROPERTIES = ("P-04.1", "P-04.2", "P-09.1", "P-09.2", "P-12.1",
             "P-DEP.1", "P-DEP.2", "P-DEP.3")


class _ImportTimeResponse:
    """只用于 import 阶段的占位响应，不参与任何断言。"""

    text = "<html><body>gh-proxy index</html></html>"
    content = b"\x00\x01favicon"


class _FakeUpstream:
    """上游替身：状态、头、body 全部由调用方给，body 长度与 Content-Length 一致。"""

    def __init__(self, status, headers, body):
        self._content = body
        self._content_consumed = True
        self.status_code = status
        self.headers = requests.structures.CaseInsensitiveDict(headers)
        self.raw = None


def _read_spec():
    text = SPECS.read_text(encoding="utf-8")
    modeled = re.search(r"^- 被建模文件：`([^`]+)`", text, re.MULTILINE)
    blob = re.search(r"^- blob：`([0-9a-f]{40})`", text, re.MULTILINE)
    declared = tuple(re.findall(r"^## (P-(?:\d+|DEP)\.\d+)\s", text, re.MULTILINE))
    if not modeled or not blob:
        print("FORMAL_RESULT: config-error（formal/specs.md 缺 被建模文件 或 blob 行）")
        raise SystemExit(3)
    if declared != PROPERTIES:
        print(f"FORMAL_RESULT: config-error（规约声明 {declared}，脚本实现 {PROPERTIES}）")
        raise SystemExit(3)
    return modeled.group(1), blob.group(1)


def _current_blob(path):
    out = subprocess.run(
        ["git", "hash-object", str(REPO / path)],
        capture_output=True, text=True, check=True,
    )
    return out.stdout.strip()


def _load_app():
    original_get = requests.get
    requests.get = lambda *args, **kwargs: _ImportTimeResponse()
    sys.path.insert(0, str(REPO))
    try:
        from app import main as ghproxy
    finally:
        requests.get = original_get
    return ghproxy


def _short(value, limit=40):
    """反例里的头值可能很长（Set-Cookie 4000 字符），只打印前若干字符。"""
    text = repr(value)
    return text if len(text) <= limit else f"{text[:limit]}…（共 {len(text)} 字符）"


def _describe(status, headers, body):
    picked = sorted(k for k in headers if k != "Content-Length")
    return f"status={status} headers={picked} body={len(body)}B"


def _combos():
    names = list(OPTIONAL_HEADERS)
    for status in STATUSES:
        for mask in range(1 << len(names)):
            headers = {name: OPTIONAL_HEADERS[name]
                       for index, name in enumerate(names) if mask >> index & 1}
            for size in BODIES:
                headers["Content-Length"] = str(size)
                yield status, dict(headers), b"x" * size


def _deployment_config():
    """从仓库 fixture 里读部署参数，不写死：模型要跟着配置走。"""
    sys.path.insert(0, str(REPO / "scripts"))
    import container_check

    conf = (REPO / "tests" / "integration" / "nginx.prod.conf").read_text(encoding="utf-8")
    read_timeout = re.search(r"uwsgi_read_timeout\s+(\d+)s", conf)
    somaxconn = os.environ.get("SOMAXCONN")
    if somaxconn is None:
        somaxconn = pathlib.Path("/proc/sys/net/core/somaxconn").read_text().strip()
    return {
        "workers": int(container_check.PROD_ENV["UWSGI_PROCESSES"]),
        "listen": int(container_check.PROD_ENV["UWSGI_LISTEN"]),
        "requests": container_check.BURST,
        "delay": container_check.ORIGIN_DELAY,
        "consume_window": container_check.CONSUME_WINDOW,
        "read_timeout": int(read_timeout.group(1)) if read_timeout else 60,
        "somaxconn": int(somaxconn),
    }


def _capacity(cfg, delay):
    """给定上游单请求耗时，返回 (有效 backlog, 最大排队等待, 排空时间)。"""
    batches = -(-cfg["requests"] // cfg["workers"])  # ceil
    return (min(cfg["listen"], cfg["somaxconn"]),
            batches * delay,
            batches * delay)


def _check_deployment(first, counts):
    """部署容量模型：把 spec 变成配置上的可判定断言，并枚举上游耗时给出边界。"""
    cfg = _deployment_config()
    effective_backlog, max_wait, drain = _capacity(cfg, cfg["delay"])

    problems = []
    if effective_backlog < cfg["requests"]:
        problems.append(f"有效 backlog {effective_backlog} < 请求数 {cfg['requests']}"
                        f"（UWSGI_LISTEN={cfg['listen']}，somaxconn={cfg['somaxconn']}）")
    if cfg["read_timeout"] < max_wait:
        problems.append(f"uwsgi_read_timeout {cfg['read_timeout']}s < 最大排队等待 {max_wait}s")
    if drain > cfg["consume_window"]:
        problems.append(f"排空 {drain}s > 窗口 {cfg['consume_window']}s")

    for name, bad in (("P-DEP.1", problems[0:1] if effective_backlog < cfg["requests"] else []),
                      ("P-DEP.2", [p for p in problems if "read_timeout" in p]),
                      ("P-DEP.3", [p for p in problems if "排空" in p])):
        if bad:
            counts[name] += 1
            first.setdefault(name, "；".join(bad))

    # 枚举上游耗时，给出「spec 还能成立的最大 T」——这才是可宣布的容量边界
    ok_delays = [d for d in range(1, 31)
                 if min(cfg["listen"], cfg["somaxconn"]) >= cfg["requests"]
                 and _capacity(cfg, d)[1] <= cfg["read_timeout"]
                 and _capacity(cfg, d)[2] <= cfg["consume_window"]]
    print(f"  部署容量：N={cfg['requests']} W={cfg['workers']} backlog={effective_backlog} "
          f"read_timeout={cfg['read_timeout']}s 窗口={cfg['consume_window']}s")
    print(f"  配置点 T={cfg['delay']}s：最大排队等待 {max_wait}s、排空 {drain}s")
    print(f"  spec 成立的上游耗时范围：T ∈ [{ok_delays[0] if ok_delays else '-'},"
          f"{ok_delays[-1] if ok_delays else '-'}] 秒"
          f"（超出就要加 worker 或放宽窗口）")


def _start_silent_listener():
    """接受连接后永不响应，用来制造真实的 ReadTimeout。"""
    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen(64)
    port = server.getsockname()[1]

    def loop():
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            threading.Thread(target=conn.recv, args=(1,), daemon=True).start()

    threading.Thread(target=loop, daemon=True).start()
    return server, port


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--deadline", type=float, default=120.0,
                        help="单次枚举时限（秒），超时判「无结论」")
    args = parser.parse_args()

    modeled, recorded = _read_spec()
    current = _current_blob(modeled)
    if current != recorded:
        print(f"FORMAL_RESULT: stale（{modeled} 的 blob 变了："
              f"规约记 {recorded[:12]}，当前 {current[:12]}）")
        print("模型没跟上代码：复审这 5 条性质后更新 formal/specs.md 的 blob 行。")
        return 2

    original_request = requests.request
    ghproxy = _load_app()
    ghproxy.white_list, ghproxy.black_list, ghproxy.pass_list = [], [], []
    ghproxy.jsdelivr = 0

    queue, calls = [], []

    def fake_upstream(method=None, url=None, **kwargs):
        calls.append({"headers": kwargs.get("headers") or {}})
        return queue.pop(0)

    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    server = make_server("127.0.0.1", 0, ghproxy.app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    silent, silent_port = _start_silent_listener()

    first, counts = {}, {name: 0 for name in PROPERTIES}
    total, started, incomplete = 0, time.monotonic(), False
    try:
        # ---------------- 第一阶段：透传族 ----------------
        requests.request = fake_upstream
        for status, headers, body in _combos():
            if time.monotonic() - started > args.deadline:
                incomplete = True
                break
            total += 1
            queue.append(_FakeUpstream(status, headers, body))
            resp = original_request("GET", base + PATH, headers=CLIENT_HEADERS,
                                    allow_redirects=False, timeout=10, stream=True)
            sent = {k.lower(): v for k, v in (calls[-1]["headers"] or {}).items()}
            combo = _describe(status, headers, body)

            problems = []
            if "host" in sent:
                problems.append("出站头里带了 Host")
            for name, value in CLIENT_HEADERS.items():
                if sent.get(name.lower()) != value:
                    problems.append(f"出站头缺 {name}（客户端发 {_short(value)}，"
                                    f"出站 {_short(sent.get(name.lower()))}）")
            if problems:
                counts["P-04.1"] += 1
                first.setdefault("P-04.1", f"{combo} → " + "；".join(problems))

            if resp.status_code != status:
                counts["P-04.2"] += 1
                first.setdefault("P-04.2", f"{combo} → 客户端拿到 {resp.status_code}")

            if resp.content != body:
                counts["P-09.1"] += 1
                first.setdefault("P-09.1",
                                 f"{combo} → 客户端拿到 {len(resp.content)}B，"
                                 f"前 16 字节 {resp.content[:16]!r}")

            missing = [f"{name}（上游 {_short(value)}，客户端 {_short(resp.headers.get(name))}）"
                       for name, value in headers.items() if resp.headers.get(name) != value]
            if missing:
                counts["P-09.2"] += 1
                first.setdefault("P-09.2", f"{combo} → " + "；".join(missing))
            resp.close()

        # ---------------- 第二阶段：上游不可达族 ----------------
        if not incomplete:
            for kind in FAILURE_KINDS:
                for path in FAILURE_PATHS:
                    for with_token in (False, True):
                        if time.monotonic() - started > args.deadline:
                            incomplete = True
                            break
                        total += 1
                        query = path + ("&" if "?" in path else "?") + TOKEN if with_token else path
                        target = ("http://127.0.0.1:1" if kind == "ConnectionError"
                                  else f"http://127.0.0.1:{silent_port}") + query
                        try:
                            original_request("GET", target,
                                             timeout=2 if kind == "ConnectionError" else 0.3)
                            raise AssertionError(f"预期 {kind} 但上游调用成功了")
                        except Exception as exc:  # 真实异常，类型与文本都不造假
                            failure = exc

                        def raiser(method=None, url=None, _exc=failure, **kwargs):
                            raise _exc

                        requests.request = raiser
                        resp = original_request("GET", base + query, headers=CLIENT_HEADERS,
                                                allow_redirects=False, timeout=10)
                        combo = f"{kind} path={path} token={with_token}"
                        body_text = resp.text

                        problems = []
                        if resp.status_code not in (500, 502):
                            problems.append(f"状态码 {resp.status_code} 不是代理失败码 {{500,502}}")
                        if with_token and TOKEN_VALUE in body_text:
                            problems.append(f"body 回显了客户端 token：{_short(body_text, 80)}")
                        if problems:
                            counts["P-12.1"] += 1
                            first.setdefault("P-12.1", f"{combo} → " + "；".join(problems))
                        requests.request = fake_upstream
    finally:
        server.shutdown()
        thread.join(timeout=5)
        silent.close()
        requests.request = original_request

    _check_deployment(first, counts)

    elapsed = time.monotonic() - started
    for name in PROPERTIES:
        mark = "OK" if not counts[name] else f"违反 {counts[name]} 次"
        print(f"  {name}  {mark}")

    if any(counts.values()):
        print("FORMAL_RESULT: violation")
        for name in PROPERTIES:
            if counts[name]:
                print(f"  {name} 首个反例：{first[name]}")
        return 1
    if incomplete:
        print(f"FORMAL_RESULT: incomplete（跑完 {total} 个组合后超时）")
        print("⚠️ 无结论 ≠ 通过：设计 §2.3 把它算红，D4 说不失败——处置待人定（§10）。")
        return 0
    print(f"FORMAL_RESULT: bounded-pass（{total} 个组合全部满足，{elapsed:.2f}s）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
