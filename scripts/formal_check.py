# -*- coding: utf-8 -*-
"""形式化检查（最小样例）：一条性质 + 有界枚举 + 三态结论 + STALE 检测。

    python scripts/formal_check.py                 # 跑 P-08.1
    python scripts/formal_check.py --deadline 5    # 改单次枚举时限

三态与退出码（设计 D4）：

| 结论 | 退出码 |
|---|---|
| violation（找到反例） | 1 |
| stale（模型与代码不同步） | 2 |
| 界限内通过 | 0 |
| 无结论（超时没跑完） | 0，但打印告警 |

规约读 `formal/specs.md`：`被建模文件` 与 `blob` 两行用于 STALE 比对，
`界限` 由本脚本按 P-08.1 的声明实现（枚举 67 个 `Content-Length`）。

两个实现要点：

1. `app/main.py` 在 import 阶段会 `requests.get` 拉首页与 favicon，这里与
   `tests/conftest.py` 一样先桩掉再导入。
2. 用例替身要打在 `ghproxy.requests.request` 上，而 `ghproxy.requests` 与
   `requests` 是同一个模块对象——补丁会波及本脚本自己发往本地服务的请求。
   因此先保存 `_original_request`，出站请求只用它。
"""

# Standard Library
import argparse
import logging
import re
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

# P-08.1 的界限：{0..64} ∪ {1e6, 1e9}
BOUND = list(range(0, 65)) + [1_000_000, 1_000_000_000]
SIZE_LIMIT = 10
PATH = "/github.com/octocat/Hello-World/archive/master.zip"


class _ImportTimeResponse:
    """只用于 import 阶段的占位响应，不参与任何断言。"""

    text = "<html><body>gh-proxy index</body></html>"
    content = b"\x00\x01favicon"


class _FakeUpstream:
    """上游替身：状态固定 200，`Content-Length` 由调用方给。

    body 长度取 `min(Content-Length, 64)`：界限里 ≤64 的取值与声明头一致；
    1e6 / 1e9 两个取值不实体化 body——客户端只读状态码（`stream=True`），不读 body。
    """

    def __init__(self, content_length):
        self._content = b"x" * min(content_length, 64)
        self._content_consumed = True
        self.status_code = 200
        self.headers = requests.structures.CaseInsensitiveDict(
            {"Content-Length": str(content_length)}
        )
        self.raw = None


def _read_spec():
    text = SPECS.read_text(encoding="utf-8")
    modeled = re.search(r"^- 被建模文件：`([^`]+)`", text, re.MULTILINE)
    blob = re.search(r"^- blob：`([0-9a-f]{40})`", text, re.MULTILINE)
    if not modeled or not blob:
        print("FORMAL_RESULT: config-error（formal/specs.md 缺 被建模文件 或 blob 行）")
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


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--deadline", type=float, default=30.0,
                        help="单次枚举时限（秒），超时判「无结论」")
    args = parser.parse_args()

    modeled, recorded = _read_spec()
    current = _current_blob(modeled)
    if current != recorded:
        print(f"FORMAL_RESULT: stale（{modeled} 的 blob 变了："
              f"规约记 {recorded[:12]}，当前 {current[:12]}）")
        print("模型没跟上代码：复审 P-08.1 后更新 formal/specs.md 的 blob 行。")
        return 2

    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    original_request = requests.request
    ghproxy = _load_app()
    ghproxy.white_list, ghproxy.black_list, ghproxy.pass_list = [], [], []
    ghproxy.jsdelivr = 0
    ghproxy.size_limit = SIZE_LIMIT

    queue = []

    def fake_upstream(method=None, url=None, **kwargs):
        return _FakeUpstream(queue.pop(0))

    requests.request = fake_upstream
    server = make_server("127.0.0.1", 0, ghproxy.app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"

    print(f"P-08.1：size_limit={SIZE_LIMIT}，界限 {len(BOUND)} 个 Content-Length，"
          f"时限 {args.deadline}s")
    started = time.monotonic()
    try:
        for value in BOUND:
            if time.monotonic() - started > args.deadline:
                print("FORMAL_RESULT: incomplete（超时未跑完）")
                print("⚠️ 无结论 ≠ 通过：设计 §2.3 把它算红，D4 说不失败——处置待人定（§10）。")
                return 0
            queue.append(value)
            resp = original_request("GET", base + PATH, allow_redirects=False,
                                    timeout=10, stream=True)
            expected = 302 if value > SIZE_LIMIT else 200
            actual = resp.status_code
            resp.close()
            if actual != expected:
                print("FORMAL_RESULT: violation")
                print(f"反例：Content-Length={value} size_limit={SIZE_LIMIT} "
                      f"expected={expected} actual={actual}")
                return 1
    finally:
        server.shutdown()
        thread.join(timeout=5)
        requests.request = original_request

    print(f"FORMAL_RESULT: bounded-pass（{len(BOUND)} 个取值全部满足，"
          f"{time.monotonic() - started:.2f}s）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
