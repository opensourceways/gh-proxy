---
name: "formal-verify"
description: "Stage 3 of gh-proxy's formal-dev workflow: executes formal_check.py (STALE + Z3), tla_check.py (dual-assertion TLC), mutation_check.py, and optional check_formal_scope.py --stage verify; enforces 5-way exit codes (0 proved / 1 violation / 2 stale / 3 incomplete=RED / 4 config-error); and applies D10 3-way counterexample disposition by reproducing counterexamples through tests/conftest.py's real-socket server. Invoke after formal-spec-review passes."
---

# Formal Verify — 验证执行、双断言变异与反例三结局（Stage 3）

锚定本仓库 `scripts/formal_check.py`、`scripts/tla_check.py`、`scripts/mutation_check.py` 与 [`doc/formal_verification_design.md`](../../../doc/formal_verification_design.md) 的 **D4、D9、D10**。

## 0. 前置条件

- `formal-spec-review`（D11）无未决 `BLOCKER`；
- `doc/specs.md` 的 `blob` 行（及可选 `spec.lock.json`）已与当前审校版本同步。

## 1. 四步执行流程

### Step 1 · 按顺序跑齐本仓库验证门禁
```bash
python scripts/formal_check.py     # 先查 STALE(2)，再跑容量模型与 Z3 证明(0/1/3/4)
python scripts/tla_check.py        # 跑 fair.cfg(必过) 与 nolimit.cfg(必违 S5-01 且必守 S5-02/Safety)
pytest tests -q -m 'not integration and not online'
python scripts/mutation_check.py
```
- 若使用 `check_formal_scope.py`，同步执行：
  ```bash
  python3 .agents/skills/formal-dev/scripts/check_formal_scope.py check \
    --base-dir . \
    --lock-file <work_dir>/spec.lock.json \
    --stage verify \
    --verify-json <work_dir>/verify_out.json
  ```
- **五态硬判据**：
  - `0` → 通过；
  - `1` → violation（进入 Step 2/3）；
  - `2` → `STALE`（停止验证，回 `formal-model` + `formal-spec-review` 复审源码改动）；
  - **`3` → `incomplete`（Z3 `unknown` / TLC 超时）→ 硬红拦合并**，必须收紧界限或优化脚本，严禁当作通过或告警；
  - `4` → `config-error`（修缺失的 Java/`tla2tools.jar`/规约编号错位/零 Mutant）。

### Step 2 · 核验双断言 Mutant 与前瞻性敏感度（D12）
- 任何负向配置（如 `nolimit.cfg`）若未报目标性质违反，或误报了 `forbidden` 性质违反 → 立即判红，回 `formal-model` 排查空真规约或坏 Mutant，禁止删掉负向配置凑绿灯。
- 首次上线新模型时，按 D12 做一次**前瞻性敏感度验证**：临时预埋贴近真实的退化，确认它能绕过普通 `pytest` 而被模型/穷举矩阵抓红，验证完还原。

### Step 3 · 意外反例处置：实测复现 + D10 三结局
对解析模型（Z3）或状态机模型（TLA+）报出的意外反例，**禁止直接当 Bug 改代码**，必须先通过 `tests/conftest.py` 的真实 socket 自起服务入口（或 `tests/integration/` 容器环境）写一条最小复现用例，按 **D10 三结局**判定：

| 结局 | 真实实现复现结果 | 判定与动作 |
|---|---|---|
| **① 真 Bug** | 复现成功，且违反业务预期 | **保留该失败用例作永久回归测试**（上方标 `# 性质：Sx-xx <一句话>`），交 `formal-deliver` 修复代码 + 同步模型 |
| **② 模型-代码漂移** | 真实实现无法复现（代码已有保护） | 记录实测证据，回 `formal-model` 修正模型假设、重跑 `formal-spec-review` |
| **③ 规约写漏边界** | 复现成功，但那是真实预期行为（如 `Location` 跨站跟随） | 升级回 `formal-intent` 新增 Decision Card 请领域负责人修订规约 |

> 注：`tests/test_passthrough_matrix.py` 与 `tests/test_unreachable_matrix.py` 直接打真实 `app/main.py`，违反即真实复现，只需核查假上游/假设是否现实。

### Step 4 · 放行至 `formal-deliver`
- 所有预期 PASS 门禁退出 `0`、负向双断言配置按预期捕获、所有意外反例已归类处置 → 进入 [`../formal-deliver/SKILL.md`](../formal-deliver/SKILL.md)。

## 2. 反模式清单

- 把 Z3 `unknown` 或 TLC 超时忽略为黄灯放行（违反 D4）
- 把运行结论写进 `doc/specs.md`（污染声明式输入）
- 看到模型反例不写入口复现用例就直接改 `app/main.py`（容易修到模型里的假问题）
- 在 `tla_check.py` 里只查退出码非零，不查 `required` 与 `forbidden` 字符串
