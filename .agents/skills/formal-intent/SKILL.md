---
name: "formal-intent"
description: "Stage 1 of gh-proxy's formal-dev workflow: establishes property selection criteria (the Oracle Problem, D5), writes 4-part declarative specs (condition/assumptions/bounds/assertion, D6), surfaces append-only Decision Cards checking bidirectional completeness (Safety + Liveness), declares Guarantee Edges / Not Promised, and runs a comprehension check before modeling or coding. Invoke at the start of Mode A forward PDD or when escalating a spec gap (D10 outcome 3)."
---

# Formal Intent — 性质入选、决策卡与四段规约起草（Stage 1）

锚定本仓库 [`doc/formal_verification_design.md`](../../../doc/formal_verification_design.md) 的 **§4（Oracle Problem）、D1、D2、D5、D6** 与 [`doc/specs.md`](../../../doc/specs.md)。

## 0. 为什么这一步必须由人拍板（Oracle Problem）

- 用例有期望输出当 oracle；模型有 `doc/specs.md` 当 oracle；
- **选哪些性质值得建模没有机器 oracle**——只有领域负责人能判断违反后果有多重。
- 本仓库已签入选标准（D5，满足其一才进入形式化建模）：
  1. 客户端拿到的响应与上游不一致（状态、头、字节），导致调用方误判（如 `#2478`）；
  2. 上游或代理资源（worker、连接、请求）被重复使用或永久不释放（如 S5-01）；
  3. 请求被静默丢弃或永久等待。

> **硬门禁**：人工签字确认 Decision Cards 前，禁止写形式化模型（`formal/`）或修改 `app/`。

## 1. 四步执行流程

### Step 1 · 先读真实代码与现行 `doc/specs.md`
- 阅读相关路径（`app/main.py`、`app/uwsgi.ini`、`tests/integration/nginx.prod.conf`、`doc/specs.md`）。
- 提每张 Decision Card 前，先用 2–4 句话写清**当前代码与部署配置实际怎么做的（附 `file:line`）**，让人无需翻源码即可裁决。

### Step 2 · 起草意图文档与声明式四段性质
基于 [`../formal-dev/templates/intent.md`](../formal-dev/templates/intent.md) 起草意图，同时对照 `doc/specs.md` 的 D1/D2 粒度规则：
1. **原子拆句（D1）**：每条性质只说一件可判定的事（编号 `<spec 号>-<两位序号>`，如 `S5-01`），绝不把两件事并成一句；
2. **明确去向（D2）**：
   - 有形式化模型的性质 → 进 `doc/specs.md` 写完整四段：**条件 / 假设 / 界限 / 断言**（第四段写“断言什么”，**严禁把运行结论写回 `doc/specs.md`**）；
   - 单点性质与穷举矩阵 → 写在用例上方 `# 性质：<编号> <一句话>`，确保同一编号全仓一句话完全一致（`test_property_sentences_are_consistent`）。
3. **不可变决策卡（Append-Only `DC-01`, `DC-02`, ...）**：
   - 专门核查**双向完备性**：Safety（坏事不发生）是否漏了 Liveness / 可用性（好事最终发生）？典型案例：`S5` 拆成 `S5-01`（worker 释放）和 `S5-02`（请求有结果），防止 nginx 60s 504 掩盖 worker 卡死；
   - 若后续修订已签表述（如 D5 排除 `Location`），新增 `DC-0X` 标 `Supersedes: DC-0Y`，不静默覆盖旧记录。
4. **Guarantee Edges / Not Promised**：
   - 显式声明前提假设（如“1 worker 一次只处理 1 请求”“忽略 worker 启动瞬态”）与不承诺项（如真实墙钟、nginx 访问日志脱敏等）。
5. **Comprehension Check**：给 1–2 道具体边界场景小测，确认双方对签字语义零歧义。

### Step 3 · 等待人签字
- 简洁呈现 Decision Cards 与确认题；获批后标注 `SIGNED (YYYY-MM-DD)`。

### Step 4 · 移交 `formal-model`
- 将签字后的意图与选定后端（`tla.md` 或 `z3.md`）交给 [`../formal-model/SKILL.md`](../formal-model/SKILL.md)。

## 2. 反模式清单

- 用“要紧的性质”“大概”等不可判定措辞替代 D5 三条具体后果
- 一条性质里塞进两个独立断言（如把“客户端有结果”与“worker 释放”混成一句）
- 把单请求穷举矩阵误写成形式化证明，或把运行结果写进 `doc/specs.md`
- 改了 `doc/specs.md` 里的性质一句话却忘记同步 `tests/` 里的 `# 性质：` 声明
