# Backend Guide · TLA+ / TLC（`gh-proxy`）

> 对应本仓库：`formal/tla/GhProxyWorkers.tla`、`formal/tla/fair.cfg`、`formal/tla/nolimit.cfg`、`scripts/tla_check.py`、`.github/workflows/test.yaml` (`tla` job)。

## 1. 适用边界

- **用 TLA+ / TLC**：有状态并发交错、队列/worker 占用、死锁与活性找环（如 S5-01 worker 释放 vs S5-02 客户端 504），枚举与闭式解均无法替代。
- **不用 TLA+**：单请求无状态有限组合（归 `tests/test_passthrough_matrix.py` 等穷举矩阵）；无界算术量词（归 [`z3.md`](z3.md)）。

## 2. 本仓库核心建模铁律

1. **小范围假设 + 成本上限**：用最小能暴露并发交错的常数（`Workers = 1..2`, `Requests = {1, 2, 3}`），单模型核心性质 ≤ 5 条。
2. **建模真实部署分层**：如 `GhProxyWorkers.tla` 显式建出 nginx 60s（`ClientTimeout`：客户端 504、worker 不释放）与代理自身回源超时（`ProxyTimeout`），避免只看客户端结果漏掉 worker 卡死事故。
3. **严防空真活性（Vacuous Liveness）**：
   - ❌ `<>(inFlight = {})` —— 初态 `inFlight = {}` 导致第一步就成立，永远绿（空真）；
   - ✅ `\A r \in Requests : (r \in inFlight) ~> (r \notin inFlight)`（凡占用过 → 最终必释放）。
4. **`SYMMETRY` 与 `CHECK_DEADLOCK`**：
   - 验 Liveness（`WF_vars`）必须关闭 `SYMMETRY`；
   - 若所有请求完成后允许停在终态，显式写 `CHECK_DEADLOCK FALSE`，由 Liveness 检查进展。
5. **双断言配置（`scripts/tla_check.py` 范式）**：
   - 正例（`fair.cfg`）：`required = ("No error has been found",)`，`forbidden = ("was violated", "is violated")`；
   - 负例（`nolimit.cfg`）：`required = ("Temporal property WorkerRelease was violated",)`，`forbidden = ("AllAnswered was violated", "Invariant Safety is violated")`；
   - 两边同时满足才算绿，防止模型空转或错位崩溃假捕获。

## 3. 运行方式

```bash
# 本地（需 JDK 17+ 与 .tla/tla2tools.jar，或设 JAVA / TLA2TOOLS）
python scripts/tla_check.py
```

CI（`.github/workflows/test.yaml` `tla` job）自动安装 Temurin JDK 17、拉取 `tla2tools.jar` `v1.8.0` 并执行 `python scripts/tla_check.py`；找不到工具按 `config-error` 退出 `4`，任何断言不匹配退出 `1`。
