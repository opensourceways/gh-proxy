# 缺陷回归（挂在能力下）

每条 REG 只回答四件事：**为什么测**（Why）、**打穿哪个场景**、**怎么坏的（反例）**、
**哪条用例现在锁住它**。场景定义见 [scenario_model.md](./scenario_model.md)，
用例矩阵见 [test_case_design.md](./test_case_design.md)。

本仓库的用例只有一层：`tests/test_*.py::test_*`，Flask test client 发起请求、
上游由 `FakeUpstreamResponse` 替换，不联网、不起 nginx/uWSGI。部署侧行为不在这里。

## REG-P2 上游无超时把 worker 卡死成 504（未修）

- Why：
  - 触发条件：`app/main.py` 的 `requests.request(...)` 没有 `timeout`，GitHub 侧连接挂住
  - 后果：worker 卡在 read 上直到 TCP 超时；nginx 60s 后返回 504，但 worker 不会自己回来，池子被逐个吃掉
  - 不测的风险：不加超时或去掉超时，偶发慢上游会被放大成"worker 池耗尽 + 集体 504"
- 打穿方式：注释掉 `timeout=(5, 300)`，用挂起的上游跑一条请求
- 反例：无 `timeout` 时请求挂到客户端放弃；加上后 5s 内失败
- 用例：待补（需要可控的挂起上游；离线用本地 socket 模拟）
- 意图：[INT-18](./intents.md)（未修，实现前不挂用例）
- 来源：https://github.com/opensourceways/ascend-ci-deployment/issues/2463

