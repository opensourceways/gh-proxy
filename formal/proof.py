# -*- coding: utf-8 -*-
"""S3 的形式化证明：用 Z3 对 **所有** T ≥ 0 证明容量上界，不是枚举 1..30。

--- 想证明什么 -------------------------------------------------------------

上游每个请求花 T 秒（T 是任意非负整数）。容量判据是「63 批 × T ≤ 600 秒」。
要回答的是：这个判据对**哪些** T 成立？上界到底是多少？

枚举不能回答：T 有无穷多个取值，枚举到 30 只是抽样——测完只知道 1..30 里的情况，
不知道 31 以上如何，也不知道上界是不是刚好 9。

--- 怎么证明（反证法）------------------------------------------------------

要证：对任意 T ≥ 0，判据成立 ⟺ T ≤ 9。

做法不是逐个检查 T，而是把命题**取反**交给 Z3，问它：

    存在某个 T ≥ 0，使得「判据成立」与「T ≤ 9」不一致吗？

- Z3 回答 `unsat`（不可满足）：不存在这样的 T，于是原命题对所有 T 成立 —— 这就是证明；
- Z3 回答 `sat`（可满足）：存在反例，打印一个具体的 T（我们故意把上界写成 10 时它给 T=11）；
- Z3 回答 `unknown`：求解器放弃，**不算通过**，按「无结论」处理（`formal_check.py` 退出 3）。

`unsat` 覆盖了无穷多个取值，所以它是证明，而不是「测了 30 个点都通过」。

--- 不保证什么 -------------------------------------------------------------

Z3 只保证「公式推得对」。公式本身（按批处理、忽略传输时间等假设）像不像真实部署，
不在 Z3 的职责里——那是 `doc/specs.md` 的假设段与容器实测（`tests/integration/`）要对照的事。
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
