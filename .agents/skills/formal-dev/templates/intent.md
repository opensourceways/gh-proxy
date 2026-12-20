# Intent · <Topic / 性质族名称>

> **阶段**：Stage 1 (`formal-intent`)
> **模式**：Mode A（正向 PDD）
> **状态**：`DRAFT` | `SIGNED (YYYY-MM-DD)`

---

## 1. Rough Work（架构与验证版图）

```mermaid
flowchart LR
    Client["Client"] --> Nginx["nginx (60s read_timeout)"]
    Nginx --> Worker["uWSGI / ASGI Worker"]
    Worker --> Upstream["GitHub Upstream"]
```

| 关注点 | 判据形态（设计 §2.8） | 落点 |
|---|---|---|
| <性质 1> | `TLA+ / TLC` / `Z3 SMT` / `有界穷举矩阵(非形式化)` / `单点用例` | `formal/...` 或 `tests/...` |
| <外部依赖> | `Trusted (TCB) + 实证测试` | `tcb.md` + `tests/...` |
| <不覆盖项> | `Not Promised` | 见 §4 |

---

## 2. 性质入选标准核对（D5）

- [ ] 违反会导致：客户端响应与上游不一致 / 资源重复使用或不释放 / 请求静默丢弃或永久等待
- [ ] 已拆分为原子性质（D1），准备写入 `doc/specs.md` 四段（条件 / 假设 / 界限 / 断言，不写运行结论）

---

## 3. Immutable Decision Cards（Append-Only，不静默覆写）

### DC-01 · <决策标题>
- **状态**：`PENDING` | `SIGNED (YYYY-MM-DD)`
- **Supersedes**：无
- **当前代码与配置现状**：<附 `app/main.py:line` / `nginx.prod.conf`>
- **待决歧义**（排查双向完备性：Safety vs Liveness）：<说明缺失的一半会漏掉什么事故>
- **选项与代价**：A（推荐） / B
- **最终决定**：<签字后填入>

---

## 4. Guarantee Edges / Not Promised

- **前提假设**：<如“1 worker 一次处理 1 请求”“界限内输入”>
- **明确不承诺**：<如真实墙钟耗时、nginx 访问日志脱敏等>

---

## 5. Comprehension Check（理解确认题）

1. **Q1**：<具体边界场景问题> → **预期答案**：<签字确认>
