# -*- coding: utf-8 -*-
"""S3 的形式化证明：用 Z3 对 **所有** T ≥ 0 与 **所有** 开销 c 证明容量判据，不是枚举。

--- 想证明什么 -------------------------------------------------------------

一批请求的耗时 = 上游处理时间 T + 代理自身开销 c（建连、转发、nginx 一圈）。
2000 个并发请求、K 个槽位（GH_PROXY_MAX_INFLIGHT），要分 `批数 = ceil(N/K)` 批。
在窗口内做完意味着：

    批数 × (T + c) ≤ 窗口

要回答两个问题：

1. 上游可以慢到几秒？（T 的上界）
2. 这个上界对「开销 c」有多敏感？c 不是常数——它随响应大小、客户端读速变化，
   所以我把它当成一个**只知上界**的量，一起做全量量化，而不是编一个常数。

--- 结论的形式 -------------------------------------------------------------

上界不写死，由配置推出（`theorems(cfg)`）：

    batches = ceil(N / K)
    limit   = min(proxy_read_timeout, 排空窗口)
    max_t   = limit // batches
    budget  = (limit - batches × max_t) / batches

当前容器判定配置 K=2000、窗口 600s、上游 8s：批数=1，`T + c ≤ 600`；生产默认
K=2000、nginx `proxy_read_timeout` 60s：批数=1，`T + c ≤ 60`。两个方向都证：
`overhead_budget` 给出 c 的预算，`bound_tight` 给出 T 无法再放宽。

--- 这不是这套设计的卖点 -----------------------------------------------------

容量上界本来就有闭式解（一个除法）；这里用 Z3 把式子在 ∀T、∀c 上复核一遍，
作用是「防止公式与配置脱节」，**命题本身是平凡的**。真正需要形式化方法的是
`formal/tla/GhProxyAsync.tla`（并发交错 / 活性）与 `GhProxyStreaming.tla`（G5 内存/fd）。

--- 怎么证明（反证法）------------------------------------------------------

要证「对任意 c ≥ 0 都有 P(c)」，不去逐个检查 c，而是把命题取反交给 Z3：

    存在某个 c ≥ 0 使 P(c) 为假吗？

- `unsat`（不可满足）：不存在反例，原命题对**所有** c 成立——这就是证明；
- `sat`（可满足）：存在反例，打印具体的 c；
- `unknown`：求解器放弃，**不算通过**，按「无结论」处理（`formal_check.py` 退出 3）。

--- 不保证什么 -------------------------------------------------------------

Z3 只保证公式推得对。公式里的批处理假设（每批 K 个同时进行、忽略建连与调度开销）
像不像真实部署，不在 Z3 的职责里——那由 `doc/specs.md` 的假设段与容器实测
（`tests/integration/ACCEPTANCE.md`，C3 实测 2000/2000、22.0s）对照。
实测排空时间记录在 `MEASURED_DRAIN_SECONDS`（C3，N=2000、上游 8s、批数 1）。
`run()` 检查实测值落在 `[批数×上游耗时, limit]` 内；缺实测值按无结论（退出 3）处理，
不再打印 `proved`。
"""

# Third Party Libraries
from z3 import (ForAll, Implies, Int, IntVal, Not, Real, RealVal, Solver,
                sat, unknown, unsat)

PROVED, REFUTED, UNKNOWN = "proved", "refuted", "unknown"

# 实测：容器 C3（N=2000、上游 8s、K=2000、批数=1），
# 2026-12-15 本地 18.1s / CI 22.0s；取更保守的 CI 值。
# 换拓扑或测法后必须重新测，不能沿用。
MEASURED_DRAIN_SECONDS = 22.0


def _decide(claim):
    solver = Solver()
    solver.add(Not(claim))
    verdict = solver.check()
    if verdict == unsat:
        return PROVED, ""
    if verdict == unknown:
        return UNKNOWN, solver.reason_unknown()
    if verdict == sat:
        return REFUTED, str(solver.model())
    return UNKNOWN, str(verdict)


def theorems(cfg):
    """返回 ([(性质, 名字, 陈述, claim)], 上下文)。

    上界不硬编码：由配置推出
        batches = ceil(N/K)
        limit   = min(proxy_read_timeout, 排空窗口)
        max_t   = limit // batches          ← 上游最多能慢到几秒
        budget  = (limit - batches×max_t)/batches   ← 每请求开销还剩多少
    """
    batches = -(-cfg["requests"] // cfg["slots"])  # ceil(N/K)
    limit = min(cfg["read_timeout"], cfg["consume_window"])
    max_t = limit // batches
    budget = (limit - batches * max_t) / batches

    t, c = Int("T"), Real("c")
    b, lim = IntVal(batches), IntVal(limit)
    budget_expr = (RealVal(limit) - RealVal(batches * max_t)) / RealVal(batches)

    items = [
        ("S3-03", "drain_bound",
         f"∀T≥0：{batches}×T ≤ {limit}  ⟺  T ≤ {max_t}",
         ForAll([t], Implies(t >= 0, (b * t <= lim) == (t <= IntVal(max_t))))),
        ("S3-03", "overhead_budget",
         f"∀c≥0：{batches}×({max_t} + c) ≤ {limit}  ⟺  c ≤ {budget:.3f}",
         ForAll([c], Implies(c >= 0,
                             (RealVal(batches) * (RealVal(max_t) + c) <= RealVal(limit))
                             == (c <= budget_expr)))),
        ("S3-03", "bound_tight",
         f"∀c≥0：{batches}×({max_t + 1} + c) > {limit}（T 无法再放宽）",
         ForAll([c], Implies(c >= 0,
                             RealVal(batches) * (RealVal(max_t + 1) + c) > RealVal(limit)))),
        ("S3-02", "read_timeout_covers_queue",
         f"∀c∈[0,{budget:.3f}]：{batches}×({max_t} + c) ≤ proxy_read_timeout "
         f"{cfg['read_timeout']}s",
         ForAll([c], Implies((c >= 0) & (c <= budget_expr),
                             RealVal(batches) * (RealVal(max_t) + c)
                             <= RealVal(cfg["read_timeout"])))),
    ]
    return items, {"batches": batches, "max_t": max_t, "budget": budget, "limit": limit}


def run(result, cfg, report_measured=True):
    """跑全部定理；refuted 记违反，unknown 记无结论。"""
    items, ctx = theorems(cfg)
    for prop, name, statement, claim in items:
        verdict, detail = _decide(claim)
        if verdict == PROVED:
            print(f"  证明 {name}：{statement}")
        elif verdict == REFUTED:
            print(f"  证伪 {name}：{statement}；反例 {detail}")
            result.violate(prop, f"{name} 被证伪：{statement}；反例 {detail}")
        else:
            print(f"  未证出 {name}：{statement}；Z3 返回 unknown（{detail}）——按无结论处理")
            result.incomplete = True

    if not report_measured:
        return
    if MEASURED_DRAIN_SECONDS is None:
        print("  实测排空：未记录（MEASURED_DRAIN_SECONDS=None）——按无结论处理")
        result.incomplete = True
        return

    overhead = MEASURED_DRAIN_SECONDS / ctx["batches"] - cfg["delay"]
    lower = ctx["batches"] * cfg["delay"]
    observed_budget = (ctx["limit"] - lower) / ctx["batches"]
    ok = lower <= MEASURED_DRAIN_SECONDS <= ctx["limit"]
    verdict = "在预算内" if ok else "超出预算"
    print(f"  实测排空 {MEASURED_DRAIN_SECONDS:.1f}s（批数 {ctx['batches']}，上游 {cfg['delay']}s，"
          f"每请求开销 ≈ {overhead:.3f}s；实测 T 下 c 预算 {observed_budget:.3f}s）"
          f"，模型区间 [{lower}s, {ctx['limit']}s] → {verdict}")
    if not ok:
        result.violate("S3-03",
                       f"实测排空 {MEASURED_DRAIN_SECONDS:.1f}s 不在模型区间 "
                       f"[{lower}s, {ctx['limit']}s] 内")
