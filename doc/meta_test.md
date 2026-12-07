# 元测试规则（META-TEST）

回答一个问题：**什么样的 gh-proxy 测试才算有效？**

## 分层

| 层 | 文件 | 依赖 | 默认执行 |
|---|---|---|---|
| 离线单测 | `tests/test_*.py` | 本地 Flask、临时桩 | CI 每次跑，必须全绿 |
| 在线并发 | `tests/integration/` | 真实 gh-proxy 端点（`GH_PROXY_URL`）、worker 数 | 默认跳过，手工跑 |

`app/main.py` 在 import 阶段会 `requests.get(ASSET_URL)` 拉首页与 favicon，
离线用例必须在 `tests/conftest.py` 里先桩掉，否则 CI 直接连外网。

## 规则

| 编号 | 规则 | 怎么检查 | 违反后果 |
|---|---|---|---|
| M1 | **场景可追溯**：`test_case_design.md` 引用的每个 `文件::函数` 必须存在，且每个 `S` 编号都要有行 | 自动：`tests/test_doc_traceability.py` | 文档写了但代码没有 |
| M2 | **断言锚字面量**：期望值不许用被测常量拼（如 `size_limit`），否则改常量测试也不会红 | 自动：同一元测试扫描 | 恒真测试 |
| M3 | **每条 PASS 配反例**：场景文档写明“修复/改动前的实现必须让该用例失败” | 人工评审 | 无法证明用例能抓住回归 |
| M4 | **离线可重复**：用例不联网、不依赖顺序、不共享状态（`gh` fixture 每次复位白/黑/pass/jsdelivr） | 连续跑两遍结果一致 | 随机红 |
| M5 | **门禁=全部用例通过**：CI 判据是 pytest 退出码，覆盖率不参与准入 | `.github/workflows/test.yaml` | 用数字掩盖漏测 |
| M6 | **文档与用例同 PR** | 评审 diff | 文档过期 |
| M7 | **缺陷有目标**：`regression_scenarios.md` 每条 `REG-*` 必须有 `- Why：` 且含三行——`触发条件：` / `后果：` / `不测的风险：` | 自动：`test_every_regression_has_objective` | 说不清为何而测的回归，删不删全靠猜 |
| M8 | **状态与用例一致**：`REG-P*`（未修）必须写“待补”，`REG-G*`（已闭环）不许写“待补” | 自动：`test_pending_regressions_are_marked_as_such` | 未修缺陷挂个通过用例，等于假绿 |

## 覆盖率口径

- 门禁不看覆盖率；覆盖率只是排查盲区的工具。
- 需要时本地跑：

```bash
pip install 'flask>=3,<4' 'requests>=2,<3' 'pytest>=8' pytest-cov
PYTHONPATH=$PWD pytest tests -q --cov=app --cov-report=term-missing
```

## 本地复现

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install 'flask>=3,<4' 'requests>=2,<3' 'pytest>=8'
PYTHONPATH=$PWD pytest tests -q          # 离线，CI 跑这个

# 在线并发（需要集群内可达地址；不设 GH_PROXY_URL 会 skip）
GH_PROXY_URL=http://gh-proxy.osinfra.cn GH_PROXY_WORKERS=4 \
  PYTHONPATH=$PWD pytest tests/integration -m integration -q
```

`PYTHONPATH` 必须是仓库根目录：`app/` 是命名空间包，conftest 依赖它导入 `app.main`。

## 与 git-cdn 测试口径的关系

同一套三层结构（能力 → 场景 → 用例）与门禁口径（全绿而非覆盖率），
差异在对象：git-cdn 验的是缓存/锁/回源时序，gh-proxy 验的是 URL 识别、
访问控制与重定向；两边都要求“离线可重复 + 断言锚字面量”。
