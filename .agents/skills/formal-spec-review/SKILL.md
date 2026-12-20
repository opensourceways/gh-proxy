---
name: "formal-spec-review"
description: "D11 independent read-only reviewer skill for gh-proxy: audits formal specifications (doc/specs.md) and models (formal/, formal/tla/) against real source code (app/main.py, deployment configs) in a fresh context separated from the author. Checks missing properties, unrealistic assumptions, architecture/topology drift (beyond STALE), vacuous safety/liveness, and dual-assertion mutant precision without editing specs or code. Invoke after formal-model drafts or updates any spec/model, or when STALE triggers."
---

# Formal Spec Review — D11 独立只读规约与模型审校

兑现 [`doc/formal_verification_design.md`](../../../doc/formal_verification_design.md) **D11（生成与审查分开）** 与 **§2.5（审模型保真）**。

## 0. 硬约束（只读分权）

1. **必须独立上下文**：不得由起草 `doc/specs.md` 或 `formal/` 模型的同一个 Agent/会话自审自批。
2. **严格只读（D11 原文红线）**：本 Skill **严禁修改 `doc/specs.md` 的四段、严禁修改 `formal/` 模型、严禁修改 `app/` 与 `tests/`**。唯一的写产出是结构化审校报告（如 `review.md` 或 PR 评审意见）。
3. **冲突裁决**：若审查 Agent 与起草 Agent 意见冲突，**交由领域负责人（人类）裁决**，不得互相妥协凑绿灯。

## 1. 六项必查清单（逐项对照真实源码给出证据）

审校时必须同时读取：① `doc/specs.md`；② `formal/` 与 `formal/tla/`；③ 被建模源码 `app/main.py` 及部署配置（`app/uwsgi.ini`、`tests/integration/nginx.prod.conf`、`scripts/container_check.py`）。

| # | 审查维度 | 要抓的典型缺陷 | 判定级别 |
|---|---|---|---|
| 1 | **性质遗漏与反向子句** | 只写了 Safety 漏了 Liveness；或像 S5 那样只写 `AllAnswered`（被 nginx 504 掩盖）漏了 `WorkerRelease`；或一条性质硬塞了两件事（违反 D1） | `BLOCKER` |
| 2 | **空真性检查（Vacuity Check）** | 不变式或活性永远成立——例如初态即满足 `<>(inFlight = {})`，或强前置条件导致任何动作都不会触发目标分支；或者负向配置/Mutant 根本打不红目标性质 | `BLOCKER` |
| 3 | **Model–Code 保真度** | 模型的动作边界、异常路径、重试次数、超时归属与 `app/main.py`（附 `file:line`）对不上（如 `requests` 未传 `timeout` 却在模型里默认 `TimeoutEnabled = TRUE`） | `BLOCKER` |
| 4 | **架构 / 拓扑漂移（STALE 盲区）** | `STALE` 只看 `app/main.py` blob，**抓不到架构/部署漂移**——必须人工核查：uWSGI 进程/线程模型是否仍是“1 worker = 1 请求”？是否已迁移 ASGI？nginx `read_timeout` / `worker_connections` 与模型假设是否一致？ | `BLOCKER` |
| 5 | **双断言 Mutant 精准度** | 负向配置（如 `nolimit.cfg`）是否同时断言了 `required`（目标性质必违）与 `forbidden`（`Safety` / 无关性质不许违）？是否仅因语法错或类型错假捕获？ | `BLOCKER` / `WARN` |
| 6 | **诚实声明与工具边界（§2.8）** | 是否把 `tests/` 有界穷举误写成形式化验证？是否把平凡算术闭式解夸大成证明卖点？是否漏写了 `Not Promised` 或将运行结论误写回了 `doc/specs.md`？ | `WARN` / `BLOCKER` |

## 2. 审校报告输出格式

每条发现必须带**精确证据（文件路径 + 行号或反例推演）**，禁止空泛评价：

```markdown
# Formal Spec Review Report

- **审查对象**：`<doc/specs.md 章节 + formal/...>`
- **对照源码与配置**：`app/main.py`（blob `<hash>`）、`app/uwsgi.ini`、`tests/integration/nginx.prod.conf`
- **总结论**：`PASS`（0 BLOCKER）| `CHANGES_REQUESTED`（N BLOCKER）

## Findings

### [BLOCKER-01] <一句话问题>
- **维度**：<1..6>
- **证据**：`<model_file:line>` vs `<source_file:line>`
- **风险**：<若不修会漏掉哪类真实事故或造成什么假绿灯>
- **建议动作**：<回 formal-model 修改模型 / 升级回 formal-intent 请人重签>

## Verified Checks
- [x] 空真性检查（含负向配置双断言核对）
- [x] 架构/拓扑假设核对（STALE 盲区覆盖）
- [x] 性质与 `doc/specs.md` 四段声明式纪律核对
```

## 3. 放行门槛

- 凡存在任意 `BLOCKER` → 退回 [`../formal-model/SKILL.md`](../formal-model/SKILL.md)（若属规约边界争议则退回 [`../formal-intent/SKILL.md`](../formal-intent/SKILL.md)），修改后重新审查；
- 0 `BLOCKER` → 放行进入锁定与 [`../formal-verify/SKILL.md`](../formal-verify/SKILL.md)。
