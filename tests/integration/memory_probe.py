# -*- coding: utf-8 -*-
"""T5：大响应下量 uvicorn 的 RSS 与 fd，验证 G5（内存与 fd 不随 body 增长）。

在容器内跑，只依赖标准库与 /proc：

1. 找到监听 8000 的 uvicorn 进程；
2. 记基线 RSS / fd；
3. 发一个 826MB 级大响应，流式读完（不整体读入）；
4. 同时每 50ms 采样 RSS / fd，取峰值；
5. 输出 JSON：字节数、耗时、RSS / fd 的基线与峰值。

断言由 scripts/container_check.py 的 check_c5 做。
"""

# Standard Library
import json
import os
import threading
import time
import urllib.request

URL = "http://127.0.0.1:80/github.com/octocat/Hello-World/archive/big"


def find_uvicorn():
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open("/proc/%s/cmdline" % name, "rb") as handle:
                cmdline = handle.read()
        except OSError:
            continue
        if b"uvicorn" in cmdline and b"8000" in cmdline:
            return int(name)
    raise RuntimeError("找不到监听 8000 的 uvicorn 进程")


def read_rss_kb(pid):
    try:
        with open("/proc/%d/status" % pid) as handle:
            for line in handle:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except OSError:
        return 0
    return 0


def read_fds(pid):
    try:
        return len(os.listdir("/proc/%d/fd" % pid))
    except OSError:
        return 0


def main():
    pid = find_uvicorn()
    base_rss = read_rss_kb(pid)
    base_fd = read_fds(pid)
    peak = {"rss": base_rss, "fd": base_fd}
    stop = threading.Event()

    def sample():
        while not stop.is_set():
            peak["rss"] = max(peak["rss"], read_rss_kb(pid))
            peak["fd"] = max(peak["fd"], read_fds(pid))
            time.sleep(0.05)

    thread = threading.Thread(target=sample, daemon=True)
    thread.start()
    started = time.monotonic()
    result = {"status": None, "bytes": 0, "error": None}
    try:
        response = urllib.request.urlopen(URL, timeout=900)
        result["status"] = response.getcode()
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            result["bytes"] += len(chunk)
    except Exception as exc:  # 记录而不是吞掉
        result["error"] = "%s: %s" % (type(exc).__name__, exc)
    elapsed = time.monotonic() - started
    stop.set()
    thread.join(timeout=2)

    result.update({
        "elapsed": round(elapsed, 2),
        "pid": pid,
        "baseline_rss_kb": base_rss,
        "peak_rss_kb": peak["rss"],
        "baseline_fd": base_fd,
        "peak_fd": peak["fd"],
    })
    print(json.dumps(result))


if __name__ == "__main__":
    main()
