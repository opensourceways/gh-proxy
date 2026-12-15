# -*- coding: utf-8 -*-
"""S3 的形式化证明：用 Z3 对 **所有** T ≥ 0 证明容量上界，不是枚举 1..30。

三件事只有形式化才能说清，枚举说不了：

1. 判据对任意大的 T 都成立/不成立——枚举到 30 只是抽样；
2. 「最大可用上游耗时」`maxT = min(read_timeout, D) // 批数` 是**紧的**：
   任何 T > maxT 都必然违反，不是「没测到更大的」；
3. 两条判据（不 504、能排空）合并后的上界就是两者取小。

Z3 给 `unsat`（否命题不可满足）才算证明；`unknown` 是没证出来，按「无结论」处理，
不许当成通过；`sat` 是反例，打印一个具体的 T。
"""

# Third Party Libraries
from z3 import ForAll, Implies, Int, IntVal, Not, Solver, sat, unknown, unsat

PROVED, REFUTED, UNKNOWN = "proved", "refuted", "unknown"


def _decide(body, witness_limit):
    """对 ∀T≥0: body(T) 求解；refuted 时给一个具体反例 T。"""
    t = Int("T")
    solver = Solver()
    solver.add(Not(ForAll([t], Implies(t >= 0, body(t)))))
    verdict = solver.check()
    if verdict == unsat:
        return PROVED, ""
    if verdict == unknown:
        return UNKNOWN, solver.reason_unknown()
    if verdict != sat:
        return UNKNOWN, str(verdict)

    # 反例：在小范围内找一个使 body 为假的 T（仅用于报错，不参与证明）
    for k in range(0, witness_limit + 3):
        probe = Solver()
        probe.add(Not(body(IntVal(k))))
        if probe.check() == sat:
            return REFUTED, f"T={k}"
    return REFUTED, "T 超出报错探测范围"


def theorems(cfg):
    """返回 [(名字, 一句陈述, body(T))]，body 对任意 T 量化。"""
    batches = -(-cfg["requests"] // cfg["workers"])  # ceil(N/W)，正整数
    limit = min(cfg["read_timeout"], cfg["consume_window"])
    max_t = limit // batches
    b, lim = IntVal(batches), IntVal(limit)
    rt = IntVal(cfg["read_timeout"])

    out = [
        ("drain_bound",
         f"∀T≥0：排空 {batches}·T ≤ {limit}  ⟺  T ≤ {max_t}",
         lambda t: (b * t <= lim) == (t <= IntVal(max_t))),
        ("bound_tight",
         f"∀T≥0：T > {max_t}  ⟹  排空 {batches}·T > {limit}",
         lambda t: Implies(t > IntVal(max_t), b * t > lim)),
    ]
    if cfg["read_timeout"] >= cfg["consume_window"]:
        out.append(("timeout_not_binding",
                    f"read_timeout {cfg['read_timeout']}s ≥ 窗口 {cfg['consume_window']}s，"
                    f"排空判据更强",
                    lambda t: Implies(b * t <= lim, b * t <= rt)))
    else:
        out.append(("timeout_binding",
                    f"read_timeout {cfg['read_timeout']}s < 窗口 {cfg['consume_window']}s，"
                    f"超时判据更强",
                    lambda t: Implies(b * t <= rt, b * t <= lim)))
    return out, max_t


def run(result, cfg):
    """跑全部定理；refuted 记违反，unknown 记无结论。"""
    items, max_t = theorems(cfg)
    for name, statement, body in items:
        verdict, detail = _decide(body, max_t)
        if verdict == PROVED:
            print(f"  证明 {name}：{statement}")
        elif verdict == REFUTED:
            print(f"  证伪 {name}：{statement}；反例 {detail}")
            result.violate("S3-03", f"{name} 被证伪：{statement}；反例 {detail}")
        else:
            print(f"  未证出 {name}：{statement}；Z3 返回 unknown（{detail}）——按无结论处理")
            result.incomplete = True
