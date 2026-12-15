# -*- coding: utf-8 -*-
"""并发与 worker 饱和：需要真实 gh-proxy 端点，默认跳过。

单测只能覆盖 Flask 逻辑；"超过 4 个 worker 会排队、60s 后 504、突发后能恢复"
发生在 nginx → uWSGI 这一跳，必须打真实部署。

运行方式（集群内可达的地址）：

    export GH_PROXY_URL=http://gh-proxy.osinfra.cn
    export GH_PROXY_WORKERS=4          # 与 UWSGI_PROCESSES 一致
    pytest tests/integration -m integration -q

断言只锁两件不该变的事：
1. 突发并发不会让请求无限挂住（超时上限内一定有结果）；
2. 突发结束后服务能恢复到 200。
"""

# Standard Library
import os
import time
from concurrent.futures import ThreadPoolExecutor

# Third Party Libraries
import pytest
import requests

BASE = os.getenv("GH_PROXY_URL", "").rstrip("/")
WORKERS = int(os.getenv("GH_PROXY_WORKERS", "4"))
# 默认挑一个体积足够大的 release 资产，让每个请求占住 worker 足够久
SLOW_PATH = os.getenv(
    "GH_PROXY_SLOW_PATH",
    "/github.com/astral-sh/uv/releases/download/0.4.18/uv-x86_64-unknown-linux-gnu.tar.gz",
)
BURST_TIMEOUT = float(os.getenv("GH_PROXY_BURST_TIMEOUT", "90"))

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not BASE, reason="设置 GH_PROXY_URL 后运行（需要真实部署）"),
]


def _hit(path, timeout):
    started = time.monotonic()
    try:
        resp = requests.get(BASE + path, timeout=timeout, stream=True)
        resp.close()
        return resp.status_code, time.monotonic() - started
    except requests.Timeout:
        return "timeout", time.monotonic() - started
    except requests.RequestException as exc:  # 连接被拒 / 重置
        return type(exc).__name__, time.monotonic() - started


def test_burst_over_workers_never_hangs():
    """并发 workers+2 时：请求必须在预算内结束，只能是 200/502/504。"""
    burst = WORKERS + 2

    with ThreadPoolExecutor(max_workers=burst) as pool:
        results = list(pool.map(lambda _: _hit(SLOW_PATH, BURST_TIMEOUT), range(burst)))

    statuses = [status for status, _ in results]
    # 排队、504、502 都算“可预期的失败”；不允许出现 None/无限等待
    assert all(status in (200, 502, 504, "timeout") for status in statuses), statuses
    # 每个请求都必须在预算内结束（timeout 自己也有上限）
    assert all(elapsed <= BURST_TIMEOUT + 5 for _, elapsed in results), results
    # 至少有一个请求拿到了明确结果，证明不是整条链路卡死
    assert any(status in (200, 502, 504) for status in statuses), statuses


def test_service_recovers_after_burst():
    """突发结束后，正常请求必须重新拿到 200。"""
    status, elapsed = _hit(SLOW_PATH, timeout=30)

    assert status == 200, f"突发后未恢复：status={status}, elapsed={elapsed:.1f}s"
