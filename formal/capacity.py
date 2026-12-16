# -*- coding: utf-8 -*-
"""C 部署容量模型：排队算术，不是仿真。

把 `tests/integration/ACCEPTANCE.md` 的部署验收 spec 变成配置上的可判定断言
（S3-01 / S3-02 / S3-03），并枚举上游耗时给出容量边界。

参数不写死：`scripts/container_check.py` 的常量、`tests/integration/nginx.prod.conf`
的 `proxy_read_timeout` 与 nginx `listen backlog`、`start.sh` 的 uvicorn `--backlog`。

S3-01 要求 nginx :80 与 uvicorn :8000 两个 accept queue 的 effective backlog 都不低于
实测下限（`container_check.MIN_BACKLOG`）。2000 是并发请求数，不是队列里必须同时
排队的连接数；下限由 C3 负控校准，不是 N。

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
sys.path.insert(0, str(REPO / "scripts"))

# Local Modules
import container_check  # noqa: E402
from .spec import Result  # noqa: E402

CONTAINER_SOMAXCONN = 4096   # 容器实测，见 tests/integration/ACCEPTANCE.md
PROD_SOMAXCONN = 128         # 生产 Pod 实测 2026-12-14
PROD_SLOTS = 2000            # 生产槽位上限（GH_PROXY_MAX_INFLIGHT 默认值）


def deployment_config(somaxconn=None, slots=None, read_timeout=None,
                      listen=None, uvicorn_backlog=None, connections=None):
    conf = (REPO / "tests" / "integration" / "nginx.prod.conf").read_text(encoding="utf-8")
    start = (REPO / "start.sh").read_text(encoding="utf-8")
    # ASGI 版没有 worker：并发上限是槽位（GH_PROXY_MAX_INFLIGHT）
    read_timeout_match = (re.search(r"proxy_read_timeout\s+(\d+)s", conf)
                          or re.search(r"uwsgi_read_timeout\s+(\d+)s", conf))
    nginx_backlog_match = re.search(r"listen\s+[^;]*\bbacklog=(\d+)", conf)
    uvicorn_backlog_match = re.search(r"--backlog\s+(\d+)", start)
    if somaxconn is None:
        somaxconn = os.environ.get("SOMAXCONN", CONTAINER_SOMAXCONN)
    return {
        "slots": int(slots if slots is not None
                     else container_check.PROD_ENV["GH_PROXY_MAX_INFLIGHT"]),
        "listen": int(listen if listen is not None
                      else (nginx_backlog_match.group(1)
                            if nginx_backlog_match else 511)),
        "uvicorn_backlog": int(uvicorn_backlog if uvicorn_backlog is not None
                               else (uvicorn_backlog_match.group(1)
                                     if uvicorn_backlog_match else 2048)),
        "connections": int(connections if connections is not None else 8192),
        "requests": container_check.BURST,
        "delay": container_check.ORIGIN_DELAY,
        "consume_window": container_check.CONSUME_WINDOW,
        "read_timeout": int(read_timeout if read_timeout is not None
                            else (read_timeout_match.group(1) if read_timeout_match else 60)),
        "somaxconn": int(somaxconn),
    }


def effective_backlogs(cfg):
    """两个 listener 的有效 accept queue：各取 min(配置 backlog, somaxconn)。"""
    return (min(cfg["listen"], cfg["somaxconn"]),
            min(cfg["uvicorn_backlog"], cfg["somaxconn"]))


def backlog_problems(cfg):
    """S3-01：nginx 和 uvicorn 两个 listener 的 effective backlog 都要 ≥ 实测下限。"""
    nginx_eff, uvicorn_eff = effective_backlogs(cfg)
    floor = container_check.MIN_BACKLOG
    out = []
    if nginx_eff < floor:
        out.append(
            f"nginx effective backlog {nginx_eff} < 下限={floor}"
            f"（listen backlog={cfg['listen']}，somaxconn={cfg['somaxconn']}）")
    if uvicorn_eff < floor:
        out.append(
            f"uvicorn effective backlog {uvicorn_eff} < 下限={floor}"
            f"（--backlog={cfg['uvicorn_backlog']}，somaxconn={cfg['somaxconn']}）")
    return out


def capacity(cfg, delay):
    """给定上游单请求耗时 T，返回 (两条有效 backlog 的最小值, 最大排队等待, 排空时间)。"""
    batches = -(-cfg["requests"] // cfg["slots"])  # ceil
    return (min(effective_backlogs(cfg)),
            batches * delay,
            batches * delay)


def problems_of(cfg):
    """给出该配置的所有不成立理由；空列表表示三条都成立。"""
    batches = -(-cfg["requests"] // cfg["slots"])
    _, wait, drain, _ = _describe(cfg)
    out = []
    out.extend(backlog_problems(cfg))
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
    batches = -(-cfg["requests"] // cfg["slots"])
    print(f"  配置：K={cfg['slots']} read_timeout={cfg['read_timeout']}s "
          f"somaxconn={cfg['somaxconn']} nginx_backlog={cfg['listen']} "
          f"uvicorn_backlog={cfg['uvicorn_backlog']} 连接数={cfg['connections']} "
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
                 if min(cfg["listen"], cfg["uvicorn_backlog"], cfg["somaxconn"])
                 >= container_check.MIN_BACKLOG
                 and capacity(cfg, d)[1] <= cfg["read_timeout"]
                 and capacity(cfg, d)[2] <= cfg["consume_window"]]
    return effective_backlog, max_wait, drain, ok_delays


def run(result):
    cfg = deployment_config()
    _, max_wait, drain, ok_delays = _describe(cfg)
    nginx_eff, uvicorn_eff = effective_backlogs(cfg)

    shortfalls = backlog_problems(cfg)
    if shortfalls:
        result.violate("S3-01", "；".join(shortfalls))
    if cfg["read_timeout"] < max_wait:
        result.violate("S3-02",
                       f"proxy_read_timeout {cfg['read_timeout']}s < 最大排队等待 {max_wait}s")
    if drain > cfg["consume_window"]:
        result.violate("S3-03", f"排空 {drain}s > 窗口 {cfg['consume_window']}s")

    print(f"  容器 profile（判定用，somaxconn={cfg['somaxconn']}）："
          f"N={cfg['requests']} K={cfg['slots']} nginx_backlog={cfg['listen']} "
          f"uvicorn_backlog={cfg['uvicorn_backlog']} "
          f"effective_backlog={nginx_eff}/{uvicorn_eff} "
          f"read_timeout={cfg['read_timeout']}s 窗口={cfg['consume_window']}s")
    print(f"  配置点 T={cfg['delay']}s：最大排队等待 {max_wait}s、排空 {drain}s")
    print(f"  spec 成立的上游耗时范围：T ∈ [{ok_delays[0] if ok_delays else '-'},"
          f"{ok_delays[-1] if ok_delays else '-'}] 秒"
          f"（超出就要加槽位或放宽窗口）")

    from . import proof
    proof.run(result, cfg)

    for label, cfg2 in (
        ("生产槽位（K=2000, somaxconn=128, read_timeout=60s）",
         deployment_config(PROD_SOMAXCONN, PROD_SLOTS, 60)),
    ):
        backlog2, wait2, drain2, _ = _describe(cfg2)
        limits = []
        limits.extend(backlog_problems(cfg2))
        if cfg2["read_timeout"] < wait2:
            limits.append(f"read_timeout {cfg2['read_timeout']}s < 排队 {wait2}s")
        if drain2 > cfg2["consume_window"]:
            limits.append(f"排空 {drain2}s > 窗口 {cfg2['consume_window']}s")
        verdict2 = "成立" if not limits else "**不成立**：" + "；".join(limits)
        nginx2, uvicorn2 = effective_backlogs(cfg2)
        print(f"  {label}：effective_backlog={nginx2}/{uvicorn2} "
              f"排队={wait2}s 排空={drain2}s → {verdict2}")

        # 把这条配置的上界也证一遍（只打印，不参与判定）
        scratch = Result(["S3-01", "S3-02", "S3-03"])
        print(f"  ↑ 该配置的 Z3 结论：")
        proof.run(scratch, cfg2, report_measured=False)
