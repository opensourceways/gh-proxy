# 缺陷回归（挂在能力下）

每条 REG 只回答四件事：**为什么测**（Why）、**打穿哪个场景**、**怎么坏的（反例）**、
**哪条用例现在锁住它**。场景定义见 [scenario_model.md](./scenario_model.md)，
用例矩阵见 [test_case_design.md](./test_case_design.md)。

gh-proxy 有两层用例，REG 的「用例」必须标明是哪一层：

- `离线`：`tests/test_*.py::test_*`，只跑 Flask 应用，不起 nginx/uWSGI；
- `在线`：`squid-gha-integration-test` 的 O3（`only=ghproxy-hk001`），跑真实 Pod 栈。

## REG-G1 4k 响应头缓冲把上游 4xx 吞成 502

- Why：
  - 触发条件：上游（GitHub）对 404/403 返回大 Set-Cookie，实测响应头 4673 字节
  - 后果：`uwsgi_buffer_size 4k` 放不下，nginx 判响应非法，自己返回 502，客户端以为代理挂了，真实 404 丢失
  - 不测的风险：任何人把 `nginx.conf` 的缓冲改回默认值，所有带大响应头的 GitHub 失败都会变成假 502
- 打穿方式：把 `uwsgi_buffer_size` 从 64k 改回 4k（镜像默认），请求一个带大 Set-Cookie 的上游 404
- 反例：改回 4k 后 [A] 场景必须返回 502；64k 时返回真实状态码
- 用例：`在线` O3c（`only=ghproxy-hk001`：上游不存在的文件必须原样 404）
- 来源：https://github.com/opensourceways/ascend-ci-deployment/issues/2478

## REG-G2 listen 队列满直接 502

- Why：
  - 触发条件：worker 全被大 pack 占住，新连接超过 `listen` 队列长度（默认 100）
  - 后果：nginx `connect()` 拿到 `EAGAIN(11)`，直接返回 502；客户端看到的是"代理挂了"，没有任何排队信息
  - 不测的风险：把 `listen` 调小或 worker 数减少，容量回退不会有任何测试报警
- 打穿方式：1 worker + 慢请求 + 并发数超过 `listen+2`
- 反例：`UWSGI_LISTEN` 从 100 降到 10，被拒数从 48 涨到 138（本地实测）
- 用例：`在线` O3d（`only=ghproxy-hk001`，strict 下 502/504 判红）
- 来源：https://github.com/opensourceways/ascend-ci-deployment/issues/2463

## REG-P2 上游无超时把 worker 卡死成 504（未修）

- Why：
  - 触发条件：`app/main.py` 的 `requests.request(...)` 没有 `timeout`，GitHub 侧连接挂住
  - 后果：worker 卡在 read 上直到 TCP 超时；nginx 60s 后返回 504，但 worker 不会自己回来，池子被逐个吃掉
  - 不测的风险：不加超时或去掉超时，偶发慢上游会被放大成"worker 池耗尽 + 集体 504"
- 打穿方式：注释掉 `timeout=(5, 300)`，用挂起的上游跑一条请求
- 反例：无 `timeout` 时请求挂到客户端放弃；加上后 5s 内失败
- 用例：待补（需要可控的挂起上游；离线用本地 socket 模拟）
- 来源：https://github.com/opensourceways/ascend-ci-deployment/issues/2463

## REG-P1 超过 1GiB 的响应转同步转发（未修）

- Why：
  - 触发条件：clone 的 packfile 超过 `uwsgi_max_temp_file_size`（默认 1024m）
  - 后果：nginx 停止落盘、转同步转发，worker 被客户端速度拖住直到传完（实测 20MB 全同步 6.6s vs 全缓冲 34ms）
  - 不测的风险：仓库变大或限速变化后，worker 占用时间悄悄变长，表现为"偶发 504"而不是报错
- 打穿方式：把 `uwsgi_max_temp_file_size` 设成 1m，拉一个 20MB 对象，观察 backend 写完耗时
- 反例（修复后应能变红）：阈值设 1m 时 backend 写完 >5s；默认 1024m 时 <100ms
- 用例：待补（在线层需要可控大小的对象）
- 来源：无 issue（2026-12-07 本地实测发现）
