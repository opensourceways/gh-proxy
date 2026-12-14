# -*- coding: utf-8 -*-
"""C 部署容量模型：排队算术，不是仿真。

把 `tests/integration/ACCEPTANCE.md` 的部署验收 spec 变成配置上的可判定断言
（P-DEP.1 / P-DEP.2 / P-DEP.3），并枚举上游耗时给出容量边界。

参数不写死：`scripts/container_check.py` 的常量、`tests/integration/nginx.prod.conf`
的 `uwsgi_read_timeout`、`net.core.somaxconn`（可用环境变量 `SOMAXCONN` 覆盖）。
"""

# Standard Library
import os
import pathlib
import re
import sys

# Local Modules
from .runtime import REPO


def deployment_config():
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


def capacity(cfg, delay):
    """给定上游单请求耗时，返回 (有效 backlog, 最大排队等待, 排空时间)。"""
    batches = -(-cfg["requests"] // cfg["workers"])  # ceil
    return (min(cfg["listen"], cfg["somaxconn"]),
            batches * delay,
            batches * delay)


def run(result):
    cfg = deployment_config()
    effective_backlog, max_wait, drain = capacity(cfg, cfg["delay"])

    if effective_backlog < cfg["requests"]:
        result.violate(
            "P-DEP.1",
            f"有效 backlog {effective_backlog} < 请求数 {cfg['requests']}"
            f"（UWSGI_LISTEN={cfg['listen']}，somaxconn={cfg['somaxconn']}）")
    if cfg["read_timeout"] < max_wait:
        result.violate("P-DEP.2",
                       f"uwsgi_read_timeout {cfg['read_timeout']}s < 最大排队等待 {max_wait}s")
    if drain > cfg["consume_window"]:
        result.violate("P-DEP.3", f"排空 {drain}s > 窗口 {cfg['consume_window']}s")

    # 枚举上游耗时，给出「spec 还能成立的最大 T」——这才是可宣布的容量边界
    ok_delays = [d for d in range(1, 31)
                 if min(cfg["listen"], cfg["somaxconn"]) >= cfg["requests"]
                 and capacity(cfg, d)[1] <= cfg["read_timeout"]
                 and capacity(cfg, d)[2] <= cfg["consume_window"]]
    print(f"  部署容量：N={cfg['requests']} W={cfg['workers']} backlog={effective_backlog} "
          f"read_timeout={cfg['read_timeout']}s 窗口={cfg['consume_window']}s")
    print(f"  配置点 T={cfg['delay']}s：最大排队等待 {max_wait}s、排空 {drain}s")
    print(f"  spec 成立的上游耗时范围：T ∈ [{ok_delays[0] if ok_delays else '-'},"
          f"{ok_delays[-1] if ok_delays else '-'}] 秒"
          f"（超出就要加 worker 或放宽窗口）")
