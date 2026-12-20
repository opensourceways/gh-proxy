---
name: "formal-dev"
description: "Orchestrates gh-proxy's formal-verification development and CI-maintenance workflow (Mode A: forward PDD for new features/rewrites; Mode B: existing-code bug hunting and STALE re-review). Coordinates formal-intent, formal-model, formal-spec-review (D11), formal-verify, and formal-deliver across pytest exhaustive matrices, Z3 SMT (formal/proof.py), TLA+/TLC (formal/tla/), mutation_check.py, and test_doc_traceability.py. Invoke when adding/auditing formal properties, responding to STALE failures, or refactoring app/main.py or async workers in gh-proxy."
---

# Formal Dev — `gh-proxy` 形式化验证开发与维护工作流（总控入口）

本 Skill 是 `gh-proxy` 形式化验证体系（见 [`doc/formal_verification_design.md`](../../../doc/formal_verification_design.md)、[`doc/specs.md`](../../../doc/specs.md)、[`doc/meta_test.md`](../../../doc/meta_test.md)）的可执行编排入口，吸收了 PDD Kit（Intent Artifact、TCB 签字、防 Vibe Verification、PR 收据）、Humanize（Builder–Reviewer 分离与 Statement-Preservation 门禁）、Anthropic（防 Reward Hacking 与 Guarantee Edges）及本仓库 D1–D12 持续 CI 维护实践。

## 0. 何时用 / 不用

**用**：
- **Mode A（正向 PDD）**：新增高风险行为、异步化（ASGI）重写或新增 spec（如补齐 S4 持续 10 QPS、给回源加超时修复 S5-01），需要从意图签字 → 建模 → 审校 → 验证 → 交付全链路推进；
- **Mode B（存量找 Bug / `STALE` 触发复审）**：审计现有 `app/main.py` / 部署配置，或改动代码后 `scripts/formal_check.py` 报 `STALE`（退出 `2`）需要复审并同步模型。

**不用**：
- 纯文档错别字、注释或与 S1–S5 行为无关的 CI 杂项改动 → 直接常规 PR 跑完 `.github/workflows/test.yaml` 即可。

## 1. 性质形态 → 判据选型规则（设计 §2.8 & §10.0）

严禁把“有界穷举测试”包装成“形式化验证”，也严禁把平凡算术包装成证明卖点：

| 性质形态 | 选用手段 | 本仓库落点 | 算形式化验证吗？ |
|---|---|---|---|
| 单点断言（给定输入得到给定输出） | 入口层单元测试（自起服务 `tests/conftest.py`）+ `# 性质：S1-xx` 标签 | `tests/test_*.py` + `tests/mutation_registry.py` | 不算（单点样例） |
| 单请求、无状态、能直接跑真实 `app/main.py` 的有限组合 | 有界穷举矩阵（直接跑真实代码，违反即复现） | `tests/test_passthrough_matrix.py`、`tests/test_unreachable_matrix.py` | **不算**（仅覆盖枚举点） |
| 含全称量词 / 无界数值参数（$\forall T \ge 0, \forall c \ge 0$） | **SMT 求解器（Z3 反证法）** | `formal/capacity.py`、`formal/proof.py`（见 [`references/backends/z3.md`](references/backends/z3.md)） | **算**（平凡闭式解须诚实标注） |
| 有状态并发、异步交错、死锁 / 活性找环（`~>`） | **模型检测（TLA+ / TLC）** | `formal/tla/GhProxyWorkers.tla`（见 [`references/backends/tla.md`](references/backends/tla.md)） | **算**（枚举与闭式解均无法替代） |

## 2. 双模式阶段链

```mermaid
flowchart LR
    Entry["formal-dev<br/>选模式 & 选手段"]
    S1["formal-intent<br/>入选标准(D5) + 决策卡 + 四段规约"]
    S2["formal-model<br/>小范围建模 + TCB + 双断言 Mutant"]
    SR["formal-spec-review (D11)<br/>独立只读审校(保真/空真/架构漂移)"]
    S3["formal-verify<br/>五态门禁 + 反例三结局(D10)"]
    S4["formal-deliver<br/>受控修复 + 两套网并存(D7) + 收据"]

    Entry -- "Mode A: 正向 PDD" --> S1 --> S2
    Entry -- "Mode B: 找 Bug / STALE 复审" --> S2
    S2 --> SR --> S3 --> S4
    SR -. "BLOCKER 退回" .-> S2
    S3 -. "反例暴露规约缺口" .-> S1
```

## 3. 本仓库现行门禁命令与五态退出码（设计 §2.6 & D4）

```bash
pytest tests -q -m 'not integration and not online'     # 离线单测 + 5 条穷举矩阵 + 10 条元测试
python scripts/mutation_check.py                        # 改坏验证（两套网独立兜底）
python scripts/formal_check.py                          # STALE + 容量模型 + Z3 证明
python scripts/tla_check.py                             # TLA+ 双断言配置（fair + nolimit）
python scripts/container_check.py --image gh-proxy:ci   # 部署层集成验收（需 docker）
```

**五态退出码（无黄灯，红灯一律拦合并；运行结论绝不写回 `doc/specs.md`）**：

| 退出码 | 结论 | 含义 | 回退阶段 |
|---|---|---|---|
| `0` | `proved / bounded-pass` | 界限内验证通过，双断言 Mutant 全按预期捕获 | 放行 |
| `1` | `violation` | 反例 / Mutant 逃逸或错位捕获 / 收据与 TCB 缺项 | `formal-verify`（D10 反例三结局） |
| `2` | `stale` | 被建模源码变更（`blob` / `modeled_code` 变化）或冻结规约被篡改 | `formal-model` + `formal-spec-review` 复审同步 |
| `3` | `incomplete` | 超时 / 状态空间耗尽 / Z3 `unknown` | **硬红拦合并！** 回 `formal-verify` 收紧界限或修脚本 |
| `4` | `config-error` | 缺工具或 JAR、规约与模型编号错位、零 Mutant | 修配置与脚本 |

## 4. 维护成本上限与四条全局铁律（设计 §7）

- **成本上限**：单模型只描述一个模块的一小组不变式，核心性质 **≤ 5 条**；架构大改（如 uWSGI → ASGI）**重写模型**而非打补丁；控制仓库活跃模型总数，防 `STALE` 疲劳。
- **四条机械铁律**：
  1. **双向锁定**：`doc/specs.md` 的 `blob` 行 + 可选 [`scripts/check_formal_scope.py`](scripts/check_formal_scope.py) 的 `spec.lock.json` 同时守住“源码变动报 `STALE`”与“实现阶段不许偷改规约”；
  2. **Builder–Reviewer 分离（D11）**：写模型的 Agent 禁止自审，必须经 [`../formal-spec-review/SKILL.md`](../formal-spec-review/SKILL.md) 独立只读审查；
  3. **两套网并存（D7）**：绝不因建了形式化模型就删除 `tests/mutation_registry.py` 的改坏行；
  4. **无结论即红（Exit 3）**：绝不把 `unknown` 或超时降级为告警。

## 5. 共享资产与阶段 Skills

- **后端指南**：[`references/backends/tla.md`](references/backends/tla.md)、[`references/backends/z3.md`](references/backends/z3.md)
- **模板**：[`templates/intent.md`](templates/intent.md)、[`templates/tcb.md`](templates/tcb.md)、[`templates/receipt.md`](templates/receipt.md)
- **可选机械门禁脚本**：[`scripts/check_formal_scope.py`](scripts/check_formal_scope.py)（纯 stdlib，覆盖 `lock` 与 `check --stage verify|deliver`）
- **阶段 Skills**：
  - [`../formal-intent/SKILL.md`](../formal-intent/SKILL.md)
  - [`../formal-model/SKILL.md`](../formal-model/SKILL.md)
  - [`../formal-spec-review/SKILL.md`](../formal-spec-review/SKILL.md)（D11 独立只读审校）
  - [`../formal-verify/SKILL.md`](../formal-verify/SKILL.md)
  - [`../formal-deliver/SKILL.md`](../formal-deliver/SKILL.md)
