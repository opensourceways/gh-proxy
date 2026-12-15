# -*- coding: utf-8 -*-
"""C 部署容量模型：排队算术，不是仿真。

把 `tests/integration/ACCEPTANCE.md` 的部署验收 spec 变成配置上的可判定断言
（S3-01 / S3-02 / S3-03），并枚举上游耗时给出容量边界。

参数不写死：`scripts/container_check.py` 的常量、`tests/integration/nginx.prod.conf`
的 `uwsgi_read_timeout`。

`somaxconn` **钉成两个 profile**，不读宿主机 `/proc`：CI 的结论不能因为 runner 镜像
换了默认 sysctl 就变红变绿。

- `CONTAINER_SOMAXCONN`：容器实测值，性质按它判；
- `PROD_SOMAXCONN`：生产 Pod 实测值（2026-12-14），只打印，不参与判定；
- 环境变量 `SOMAXCONN` 覆盖容器 profile，用于临时评估别的目标。
"""

# Standard Library
import os
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# Local Modules
from .spec import Result  # noqa: E402

CONTAINER_SOMAXCONN = 4096   # 容器实测，见 tests/integration/ACCEPTANCE.md
PROD_SOMAXCONN = 128         # 生产 Pod 实测 2026-12-14
PROD_WORKERS = 16            # 生产常态 worker 数（UWSGI_CHEAPER_INITIAL=16，实测 17 进程）


def deployment_config(somaxconn=None, workers=None, read_timeout=None,
                      listen=None, connections=None):
    sys.path.insert(0, str(REPO / "scripts"))
    import container_check

    conf = (REPO / "tests" / "integration" / "nginx.prod.conf").read_text(encoding="utf-8")
    # 注意：PROD_ENV 的 UWSGI_PROCESSES 是上限；生产常态只有 16 个 worker（CHEAPER_INITIAL=16），
    # 模型按上限算，对并发处理能力偏乐观一倍。
    read_timeout_match = re.search(r"uwsgi_read_timeout\s+(\d+)s", conf)
    if somaxconn is None:
        somaxconn = os.environ.get("SOMAXCONN", CONTAINER_SOMAXCONN)
    return {
        "workers": int(workers if workers is not None
                       else container_check.PROD_ENV["UWSGI_PROCESSES"]),
        "listen": int(listen if listen is not None
                      else container_check.PROD_ENV["UWSGI_LISTEN"]),
        "connections": int(connections if connections is not None else 8192),
        "requests": container_check.BURST,
        "delay": container_check.ORIGIN_DELAY,
        "consume_window": container_check.CONSUME_WINDOW,
        "read_timeout": int(read_timeout if read_timeout is not None
                            else (read_timeout_match.group(1) if read_timeout_match else 60)),
        "somaxconn": int(somaxconn),
    }


def capacity(cfg, delay):
    """给定上游单请求耗时 T，返回 (有效 backlog, 最大排队等待, 排空时间)。"""
    batches = -(-cfg["requests"] // cfg["workers"])  # ceil
    return (min(cfg["listen"], cfg["somaxconn"]),
            batches * delay,
            batches * delay)


def problems_of(cfg):
    """给出该配置的所有不成立理由；空列表表示三条都成立。"""
    batches = -(-cfg["requests"] // cfg["workers"])
    effective_backlog, wait, drain, _ = _describe(cfg)
    out = []
    if effective_backlog < cfg["requests"]:
        out.append(f"backlog {effective_backlog} < 请求数 {cfg['requests']}")
    if cfg["read_timeout"] < wait:
        out.append(f"read_timeout {cfg['read_timeout']}s < 排队 {wait}s")
    if drain > cfg["consume_window"]:
        out.append(f"排空 {drain}s > 窗口 {cfg['consume_window']}s")
    if cfg.get("connections", 0) < 2 * cfg["requests"]:
        out.append(f"连接数 {cfg.get('connections')} < 2×{cfg['requests']}")
    if batches * cfg["delay"] > cfg["consume_window"]:
        out.append(f"上游 {cfg['delay']}s 时 {batches}×{cfg['delay']}={batches * cfg['delay']}s 超过窗口")
    return out


def run_profile(cfg):
    """判定单个配置（CLI 用）：算术 + Z3 上界，全部打印。"""
    from . import proof
    from .spec import Result

    result = Result(["S3-01", "S3-02", "S3-03"])
    batches = -(-cfg["requests"] // cfg["workers"])
    print(f"  配置：W={cfg['workers']} read_timeout={cfg['read_timeout']}s "
          f"somaxconn={cfg['somaxconn']} listen={cfg['listen']} 连接数={cfg['connections']} "
          f"| N={cfg['requests']} 批数={batches} 上游={cfg['delay']}s")
    proof.run(result, cfg, report_measured=False)
    problems = problems_of(cfg)
    if problems:
        print("  S3 判定：**不成立**：" + "；".join(problems))
        for name in ("S3-01", "S3-02", "S3-03"):
            result.violate(name, "；".join(problems))
    else:
        print("  S3 判定：成立")
    return result


def _describe(cfg):
    effective_backlog, max_wait, drain = capacity(cfg, cfg["delay"])
    ok_delays = [d for d in range(1, 31)
                 if min(cfg["listen"], cfg["somaxconn"]) >= cfg["requests"]
                 and capacity(cfg, d)[1] <= cfg["read_timeout"]
                 and capacity(cfg, d)[2] <= cfg["consume_window"]]
    return effective_backlog, max_wait, drain, ok_delays


def run(result):
    cfg = deployment_config()
    effective_backlog, max_wait, drain, ok_delays = _describe(cfg)

    if effective_backlog < cfg["requests"]:
        result.violate(
            "S3-01",
            f"有效 backlog {effective_backlog} < 请求数 {cfg['requests']}"
            f"（UWSGI_LISTEN={cfg['listen']}，somaxconn={cfg['somaxconn']}）")
    if cfg["read_timeout"] < max_wait:
        result.violate("S3-02",
                       f"uwsgi_read_timeout {cfg['read_timeout']}s < 最大排队等待 {max_wait}s")
    if drain > cfg["consume_window"]:
        result.violate("S3-03", f"排空 {drain}s > 窗口 {cfg['consume_window']}s")

    print(f"  容器 profile（判定用，somaxconn={cfg['somaxconn']}）："
          f"N={cfg['requests']} W={cfg['workers']} backlog={effective_backlog} "
          f"read_timeout={cfg['read_timeout']}s 窗口={cfg['consume_window']}s")
    print(f"  配置点 T={cfg['delay']}s：最大排队等待 {max_wait}s、排空 {drain}s")
    print(f"  spec 成立的上游耗时范围：T ∈ [{ok_delays[0] if ok_delays else '-'},"
          f"{ok_delays[-1] if ok_delays else '-'}] 秒"
          f"（超出就要加 worker 或放宽窗口）")

    from . import proof
    proof.run(result, cfg)

    for label, cfg2 in (
        ("生产实测（W=16, somaxconn=128, read_timeout=60s）",
         deployment_config(PROD_SOMAXCONN, PROD_WORKERS, 60)),
        ("W=16 其余取容器值（W=16, somaxconn=4096, read_timeout=600s）",
         deployment_config(CONTAINER_SOMAXCONN, PROD_WORKERS, 600)),
    ):
        backlog2, wait2, drain2, _ = _describe(cfg2)
        limits = []
        if backlog2 < cfg2["requests"]:
            limits.append(f"backlog {backlog2} < {cfg2['requests']}")
        if cfg2["read_timeout"] < wait2:
            limits.append(f"read_timeout {cfg2['read_timeout']}s < 排队 {wait2}s")
        if drain2 > cfg2["consume_window"]:
            limits.append(f"排空 {drain2}s > 窗口 {cfg2['consume_window']}s")
        verdict2 = "成立" if not limits else "**不成立**：" + "；".join(limits)
        print(f"  {label}：backlog={backlog2} 排队={wait2}s 排空={drain2}s → {verdict2}")

        # 把这条配置的上界也证一遍（只打印，不参与判定）
        scratch = Result(["S3-01", "S3-02", "S3-03"])
        print(f"  ↑ 该配置的 Z3 结论：")
        proof.run(scratch, cfg2, report_measured=False)
