# Verification Receipt · <PR / Topic 名称>

> **阶段**：Stage 4 (`formal-deliver`) — 附于 PR 正文，让 maintainer 按收据与 `doc/specs.md` 评审。
> **门禁五态退出码**：`0` 通过 / `1` violation / `2` stale / `3` incomplete（硬红）/ `4` config-error

## 1. Formally Proved / Model-Checked（已形式化验证）

| 配置 / 定理 | 工具 | 性质 | 界限 | 结论 |
|---|---|---|---|---|
| `formal/proof.py` | `z3` | S3-01…03 | $\forall T \ge 0, \forall c \ge 0$（容器 profile） | `proved (0)` |
| `formal/tla/fair.cfg` | `tlc` | S5-01, S5-02 | `Workers=2, Requests={1,2,3}` | `No error (0)` |

## 2. Empirically Checked（双断言负向配置 + 离线/改坏/穷举测试）

| 检查项 | 命令 | 结果 |
|---|---|---|
| 双断言负向配置 | `python scripts/tla_check.py`（`nolimit.cfg`：必违 `WorkerRelease`，必守 `AllAnswered`/`Safety`） | `OK` |
| 离线单测 + 穷举矩阵 + 10 条元测试 | `pytest tests -q -m 'not integration and not online'` | `PASS` |
| 改坏验证（D7 保留独立网） | `python scripts/mutation_check.py` | `PASS` |

## 3. Trusted Boundaries (TCB)

| TCB-ID | 假设摘要 | 绑定实证测试 / 核查 | 状态 |
|---|---|---|---|
| `TCB-01` | <假设内容> | `<tests/...::test_...>` | `verified` |

## 4. Not Promised / Guarantee Edges（明确不承诺）

- <明确列出模型与测试均不保证的边界，以及 `STALE` 不覆盖架构漂移的声明>
