---
name: "formal-deliver"
description: "Stage 4 of gh-proxy's formal-dev workflow: applies constrained code fixes under frozen specs (no goalpost moving, no reward hacking), preserves both formal models and mutation_registry.py (D7), enforces meta_test.md traceability rules (literal assertions, no subject constants, no skip/xfail, CI harness guard), produces a Verification Receipt, and runs full local gates before PR/commit. Invoke after formal-verify passes."
---

# Formal Deliver — 受控交付、两套网并存、元测试卫生与收据（Stage 4）

锚定本仓库 [`doc/meta_test.md`](../../../doc/meta_test.md)、`tests/test_doc_traceability.py`、`tests/mutation_registry.py` 与 [`doc/formal_verification_design.md`](../../../doc/formal_verification_design.md) 的 **D7、D9、§2.6**。

## 0. 文件分权硬约束

| 路径类别 | 权限 | 说明 |
|---|---|---|
| 冻结规约（`doc/specs.md` 已签四段 / `spec.lock.json` `specs`） | **只读** | 防止 No Goalpost Moving；若实现与规约真冲突，升级回 `formal-intent` 重签 |
| 业务实现（`app/main.py` 等） | 可写 | 按规约实现或修复；**禁止删除/短路核心业务换取安全通过**（No Reward Hacking）；改动后须经复审再同步更新 `blob` |
| `tests/mutation_registry.py` 与既有性质用例 | 只增不削 | **两套网并存（D7）**：绝不因某条性质建了形式化模型就删除对应改坏行 |
| Verification Receipt 与 PR 说明 | 可写 | 结构化呈现已证 / 已测 / 信任边界 / 不承诺项 |

## 1. 五步执行流程

### Step 1 · 受控实现或修复代码
- 若本次为纯建模/纯 Skill 变更，不碰 `app/`；
- 若修改了 `app/main.py`，改动完成后必须同步检查是否影响已建模性质与假设，经 `formal-spec-review` 确认后再更新 `doc/specs.md` 的 `blob` 行（严禁不看影响就刷哈希）。

### Step 2 · 严格遵守 `doc/meta_test.md` 元测试卫生（10 条机检全绿）
新增回归测试或 TCB 实证测试时，必须同时满足 `tests/test_doc_traceability.py` 全部约束：
1. **逐条打标签**：每个 `def test_` 上方写 `# 性质：Sx-xx <一句话>`（或合理登记 `DECLARED_OFF`），且同一性质编号的全仓一句话完全一致；
2. **禁止 `skip` / `xfail`**：标了性质的测试绝不跳过；
3. **期望值写字面量，禁止引用被测常量**：不得在断言里引用 `size_limit`、`CHUNK_SIZE` 等被测模块默认值（防默认值改坏后测试静默变绿）；
4. **入口层走自起服务**：行为测试一律通过 `tests/conftest.py` 的 `client` 真实 socket 进入，不绕过入口直调内部函数；
5. **两套网并存（D7）**：保留 `tests/mutation_registry.py` 全部改坏行，每行 `find` 在 `app/main.py` 中必须恰好命中 1 次（`count == 1`）；
6. **CI 接线守卫**：确保 `.github/workflows/test.yaml` 仍包含 `pytest tests`、`scripts/mutation_check.py`、`tests/test_online.py`、`scripts/formal_check.py`、`scripts/tla_check.py`、`scripts/container_check.py` 且在 `pull_request` 上触发。

### Step 3 · 生成 Verification Receipt（供 PR 正文使用）
按 [`../formal-dev/templates/receipt.md`](../formal-dev/templates/receipt.md) 整理收据，四桶缺一不可：
1. **Formally Proved / Model-Checked**（Z3 定理 / TLA+ 配置与界限）；
2. **Empirically Checked**（双断言负向配置 + `pytest` + `mutation_check.py` + 反例回归测试）；
3. **Trusted Boundaries (TCB)**（每条假设绑定的实证测试或生产核查记录）；
4. **Not Promised / Guarantee Edges**（不保证项 + `STALE` 盲区与架构漂移声明）。

### Step 4 · 提交前跑完本地全量门禁
```bash
pytest tests -q -m 'not integration and not online'
python scripts/mutation_check.py
python scripts/formal_check.py
python scripts/tla_check.py
# 若启用了 spec.lock.json + receipt.md：
python3 .agents/skills/formal-dev/scripts/check_formal_scope.py check \
  --base-dir . --lock-file <work_dir>/spec.lock.json \
  --stage deliver --verify-json <work_dir>/verify_out.json --receipt <work_dir>/receipt.md
```

### Step 5 · 提交并提 PR
- PR 正文附 Verification Receipt（明确标注本次哪些已形式化证明、哪些为实证测试、哪些在 TCB / Not Promised 范围内），方便 maintainer 按收据评审而非逐行盲审。

## 2. 反模式清单

- 删掉 `tests/mutation_registry.py` 里的改坏行（违反 D7）
- 改完 `app/main.py` 顺手刷一下 `doc/specs.md` 的 `blob` 而不复审模型
- 在 `tests/` 新增 `test_*.py` 却不标 `# 性质：`（`test_doc_traceability.py` 会直接红）
- 在测试期望值里引用 `size_limit` / `CHUNK_SIZE` 或挂 `@pytest.mark.skip`
- 宣称“全部验证通过”却把未跑的 `container` / `online` / `tla` 混为一谈
