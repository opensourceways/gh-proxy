---
name: "formal-model"
description: "Stage 2 of gh-proxy's formal-dev workflow: builds small-scope TLA+/TLC or Z3 models under formal/ (capped at <=5 core properties per module), writes TCB sign-off & source mappings, authors dual-assertion expected-fail configs (like nolimit.cfg), hands off to independent formal-spec-review (D11), and locks modeled source blobs / spec.lock.json. Invoke after formal-intent sign-off, on Mode B bug hunting, or when STALE (exit 2) triggers."
---

# Formal Model — 形式化建模、双断言变异与双向锁定（Stage 2）

锚定本仓库 `formal/`、`doc/specs.md`（`被建模文件` + `blob`）与 [`doc/formal_verification_design.md`](../../../doc/formal_verification_design.md) 的 **D6、D9、D11、§7**。

## 0. 前置条件

- **Mode A**：`formal-intent` 决策卡全部 `SIGNED`。
- **Mode B / `STALE` 复审**：已锁定改动源码（如 `app/main.py`）与受影响的性质清单。
- 阅读所选后端文档：[`../formal-dev/references/backends/tla.md`](../formal-dev/references/backends/tla.md) 或 [`../formal-dev/references/backends/z3.md`](../formal-dev/references/backends/z3.md)。

## 1. 五步执行流程

### Step 1 · 编写小范围模型（控制成本上限 §7）
- 单模型聚焦单一模块，核心不变式/活性总数 **≤ 5 条**；若架构发生根本变化（如 uWSGI 换 ASGI），**重写模型**而非在旧公式/旧状态机上打补丁。
- **每条性质与关键动作附中文注释**，说明它建模了现实中的哪一层（参考 `formal/tla/GhProxyWorkers.tla` 头注释与 `formal/proof.py` 文档串）。
- 参数尽量**直接从真实配置读取**（如 `formal/capacity.py` 读 `scripts/container_check.py` 与 `tests/integration/nginx.prod.conf`），避免硬编码常量漂移。
- TLA+ 活性严防**空真（Vacuous Liveness）**：必须写 `(r \in inFlight) ~> (r \notin inFlight)`，禁止 `<>(inFlight = {})`（初态即为空、永远绿）。

### Step 2 · 编写 `tcb.md` 与源码/配置映射
基于 [`../formal-dev/templates/tcb.md`](../formal-dev/templates/tcb.md) 登记：
- **被建模源码清单（STALE 范围）**：声明哪些文件由 `blob` / `modeled_code` 守卫，以及**STALE 覆盖不到的架构/部署拓扑漂移点**（例如 `nginx.prod.conf`、`uwsgi.ini`、进程线程模型）；
- **TCB 签字表（`TCB-01`, ...）**：逐条说明模型假设了什么（如“一个 uWSGI worker 一次只处理一个请求”）、若失效会打破哪条性质、以及用哪条实证测试或生产核查来守卫。

### Step 3 · 编写双断言 Mutant / 负向配置（防模型空转与 Vibe Verification）
参考 `formal/tla/nolimit.cfg` 与 `scripts/tla_check.py`：
- 每条核心性质至少配 1 个**预期失败（必抓反例）**的负向配置或 Mutant 开关；
- 同时声明 **`required`（必须被违反的目标性质）** 与 **`forbidden`（不许被违反的无关性质/类型不变式，如 `Safety` / `AllAnswered`）**——若负向配置因为无关报错而红，视为模型/配置无效。

### Step 4 · 强制交由独立只读 `formal-spec-review`（D11）审校
> **写模型的 Agent 禁止自审自批（设计 D11）。**

必须派发独立只读上下文按 [`../formal-spec-review/SKILL.md`](../formal-spec-review/SKILL.md) 对照源码与 `doc/specs.md` 审校，产出 `review.md` 并清零所有 `BLOCKER` 后才能进入 Step 5。

### Step 5 · 刷新双向锁（`doc/specs.md` `blob` + 可选 `spec.lock.json`）
1. 若修改或复审了 `doc/specs.md` 绑定的被建模文件，按 `git hash-object app/main.py` 同步更新 `doc/specs.md` 的 `blob` 行（确保 `formal/spec.py` 的 `PROPERTIES` 顺序与 `doc/specs.md` 的 `## Sx-xx` 顺序严格一致，否则 `formal_check.py` 报退出 `4`）；
2. 若使用工作区级冻结锁，运行：
   ```bash
   python3 .agents/skills/formal-dev/scripts/check_formal_scope.py lock \
     --base-dir . \
     --lock-file <work_dir>/spec.lock.json \
     --spec <spec_file> \
     --modeled-code app/main.py \
     --mutant <mutant_name> \
     --tcb TCB-01
   ```
随后交接至 [`../formal-verify/SKILL.md`](../formal-verify/SKILL.md)。

## 2. 反模式清单

- 写完模型自己通过评审，跳过 D11 `formal-spec-review`
- 只写正例配置（`fair.cfg`）不写负例双断言配置（`nolimit.cfg`）
- 把真实部署拓扑（如 nginx 60s 超时与 uWSGI worker 隔离）省略掉，导致模型漏掉真实事故形态
- 盲目刷新 `doc/specs.md` 的 `blob` 而不核对代码改动是否破坏模型假设
