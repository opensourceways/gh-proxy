# TCB Sign-Off & Source Mapping · <Topic / 模型名>

> **阶段**：Stage 2 (`formal-model`) — 经 D11 `formal-spec-review` 审校通过后冻结。

## 1. 被建模源码与 STALE 边界

| 文件路径 | 被建模职责 | STALE 覆盖方式 | STALE 抓不到的架构/拓扑漂移风险 |
|---|---|---|---|
| `app/main.py` | 代理转发、头过滤、错误处理 | `doc/specs.md` `blob` / `spec.lock.json` `modeled_code` | 若 uWSGI 换 ASGI 或更改并发模型需人工复审 |

## 2. Trusted Computing Base (TCB) 签字表

| TCB-ID | 组件 / 边界 | 模型假设契约 | 失效后果 | 绑定实证测试 / 生产核查 | 状态 |
|---|---|---|---|---|---|
| `TCB-01` | `app/uwsgi.ini` / 进程模型 | 1 worker 一次只处理 1 请求 | S5 并发上限假设失效 | `tests/integration/ACCEPTANCE.md` + 生产核查 | `verified` |

## 3. Model-to-Source 映射表

| 模型变量 / 动作 | 仓库源码或配置（`file:line`） | 抽象与降级说明 |
|---|---|---|
| `<action_or_var>` | `<path:line>` | <说明> |
