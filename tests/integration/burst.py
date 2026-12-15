# -*- coding: utf-8 -*-
"""容器内的突发客户端：并发打同一 URL，统计状态码分布。

    python3 burst.py <url> <concurrency> <timeout>

只依赖标准库；输出单行 JSON，供 scripts/container_check.py 解析。
"""

# Standard Library
import json
import sys
import threading
import time
import urllib.error
import urllib.request

url = sys.argv[1]
concurrency = int(sys.argv[2])
timeout = float(sys.argv[3])

results = []
lock = threading.Lock()
barrier = threading.Barrier(concurrency)
started = time.monotonic()


def one():
    barrier.wait()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            resp.read()
            status = resp.status
    except urllib.error.HTTPError as exc:
        status = exc.code
    except Exception as exc:  # 超时 / 连接被拒
        status = type(exc).__name__
    with lock:
        results.append(status)


threads = [threading.Thread(target=one) for _ in range(concurrency)]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join()

counts = {}
for status in results:
    key = str(status)
    counts[key] = counts.get(key, 0) + 1
print(json.dumps({"total": len(results), "counts": counts,
                  "elapsed": round(time.monotonic() - started, 1)}))
