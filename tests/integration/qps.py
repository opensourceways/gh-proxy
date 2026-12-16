# -*- coding: utf-8 -*-
"""容器内的持续 QPS 客户端（S4）。

    python3 qps.py <url> <qps> <seconds> <timeout>

按目标速率（每秒 qps 个）发起请求，持续 seconds 秒；每个请求用异步 HTTP 客户端
（镜像里已装 httpx）。输出单行 JSON：

    {"total": 12000, "counts": {"200": 12000}, "elapsed": 60.4, "target_qps": 200}
"""

# Standard Library
import asyncio
import json
import sys
import time

# Third Party Libraries
import httpx

url = sys.argv[1]
qps = float(sys.argv[2])
duration = float(sys.argv[3])
timeout = float(sys.argv[4])
total = int(qps * duration)


async def main():
    counts = {}
    limits = httpx.Limits(max_connections=max(100, int(qps * 2)),
                          max_keepalive_connections=max(100, int(qps * 2)))
    client_timeout = httpx.Timeout(timeout)
    started = time.monotonic()
    async with httpx.AsyncClient(limits=limits, timeout=client_timeout) as client:
        async def one():
            try:
                response = await client.get(url)
                status = response.status_code
                await response.aclose()
            except Exception as exc:  # 超时 / 连接失败都计入非 HTTP
                status = type(exc).__name__
            key = str(status)
            counts[key] = counts.get(key, 0) + 1

        tasks = []
        interval = 1.0 / qps
        for index in range(total):
            due = started + index * interval
            now = time.monotonic()
            if due > now:
                await asyncio.sleep(due - now)
            tasks.append(asyncio.create_task(one()))
        await asyncio.gather(*tasks)
    elapsed = time.monotonic() - started
    print(json.dumps({
        "total": total,
        "counts": counts,
        "elapsed": round(elapsed, 1),
        "target_qps": qps,
        "duration": duration,
    }))


asyncio.run(main())
