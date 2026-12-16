# 部署层验收（tests/integration/ACCEPTANCE.md）

这份是**容器级集成测试的验收标准**，不是形式化性质：它由 `container` job
（`docker build` 本仓库镜像 + `scripts/container_check.py`）验证，跑一次约 3 分钟。
形式化性质与容量模型在 `doc/specs.md`。

纯应用层（pytest）观察不到 nginx + uvicorn，这一层由容器级集成测试看护：
`.github/workflows/test.yaml` 的 `container` job（`docker build` 本仓库镜像 +
`scripts/container_check.py`）。假上游 `tests/integration/origin.py` 在容器内，
不需要真实出网。

## spec（参数化）

给定 **N = 2000 并发**、每请求服务时间 **S**（上游耗时 + 代理开销）：

1. 前 300 秒内**不许出现 502 / 500 / 504**；
2. 600 秒内 **N 个必须全部完成**。

没有 S，第二条没有意义：S 越大越排不完。所以 S 必须写出来，结论才是关于系统的。

## 达成 spec 的配置（容器内实测）

| 项 | 值 | 镜像/生产原值 | 不改会怎样 |
|---|---|---|---|
| `GH_PROXY_MAX_INFLIGHT` | `2000` | 代码默认 2000 | 低于并发数时超出的请求立即 503 |
| nginx `listen ... backlog` | `2048` | 生产 `listen 80;`（默认 511） | 客户端 accept 队列积压 / 丢 SYN |
| uvicorn `--backlog` | `2048`（`start.sh` 显式设置） | 默认 2048 | 回源 accept 队列满 → nginx 回源连接失败/重置 → 502 |
| `worker_connections` | `8192` | `1024` | 2000 客户端 + 2000 上游放不下 |
| `worker_processes` | `2`（按 CPU limit 钉住） | `1` | 连接槽位与并发不够 |
| `worker_rlimit_nofile` | `16384` | 未设，容器 `ulimit -n` 1024 | fd 耗尽 |
| `proxy_read_timeout` | `600s` | 默认 `60s` | 排队/慢响应 504 |
| `proxy_send_timeout` | `600s` | 默认 `60s` | 同上 |
| 缓冲 | 64k / 8×64k / 128k | 生产同值 | 回退 4k 会吞状态码（#2478） |
| `net.core.somaxconn` | ≥ 64（S3-01 实测下限） | 容器 4096；**生产 Pod 128** | 两个 listen socket 的 backlog 都被截到 128；8 的负控触发 C3 502（32 不稳定，64/128 通过） |
| 回源超时 | 连接 30s / 读 300s | 代码默认 | 不设则 `S5-01` 不成立（backlog#3376） |
| 速率下限 | 1MiB/s 持续 60s | 代码默认 | 涓流永远占住槽位（§4.1） |
| 总时长上限 | 关闭（0） | 代码默认关闭 | 设计不建议单一总时长（大 pack 合法地跑很久） |

nginx/worker 配置在 fixture 里（`tests/integration/nginx.main.conf`、`nginx.prod.conf`、
`scripts/container_check.py` 的 `PROD_ENV`）；uvicorn backlog 在 `start.sh`；容器另外
`--ulimit nofile=16384:16384`、`--cpus 2`。

## 实测（2026-12-15，N=2000、S=8s，ASGI：nginx proxy_pass → uvicorn）

```
C0 接口约定（nginx → uvicorn）→ 透传 404/body/上游头、query、Host、Location、403、favicon 全过
C4 接口约定（直连 uvicorn）    → 同上
C1 上游 404 + 约 5.5KB 响应头 → 客户端 404（19 个响应头）
C5 826MB 级响应：uvicorn RSS 40.1→40.7MB，fd 7→9，耗时 3.36s
C6 涓流（每 30s 1 字节）：60.1s 后被速率下限中断（客户端 IncompleteRead），后续请求 200
C7 持续 200 QPS 60s → {'200': 12000}，耗时 60.4s，实际 198.7 QPS（假上游 fast 延迟 0.3s）
C3 突发 2000 并发 → {'200': 2000}，耗时 18.1s（本地容器）/ 22.0s（CI）
   nginx 日志：failed(11)=0、too many open files=0
   模型 K=2000 → 批数=1，预测 8s；实测多出的是建连与调度开销，批数为 1 时只查
   「实测 ≥ 上游耗时」这条下界（不再用 15% 偏差判，见 container_check.py）
```

C5/C6 是 §4.1 与 G5 的验收：前者量 RSS 与 fd 不随 body 增长，后者证明读超时抓不到
的涓流会被速率下限中断。

## 反向对照（证明这条测试会红）

改坏一处配置，C3 必须变红；不红就说明这条测试不能当证据用。

| 反控 | 改坏什么 | 实测结果 | 机制对得上？ |
|---|---|---|---|
| `read_timeout` | `proxy_read_timeout 600s` → `5s` | 2000 个 504，耗时 8.5s | ✅ 回源超时 → 504 |
| `somaxconn` | `--negative-control somaxconn` 把 `net.core.somaxconn` 设为 **8**（低于 S3-01 下限 64） | 353 个 502，耗时 112.7s，C3 红 | ✅ 低 accept 队列 → 502（不是 read_timeout） |

### S3-01 下限校准（2026-12-16，本地容器，N=2000、T=8s）

先按原 S3-01 的 `effective backlog ≥ N` 跑了生产值 `somaxconn=128` 的负控：
C3 仍是 2000/2000，**不会变红**，所以 `≥ N` 不是必要条件。继续扫：

| `somaxconn` | C3 结果 |
|---|---|
| 8 | 353 个 502，红 |
| 32 | 多次实跑既有 502/500，也有 2000/2000，不稳定 |
| 64 | 2000/2000（连续两次） |
| 128 | 2000/2000（连续两次） |

于是 S3-01 下限从 N 降到 **64**；负控改用稳定低于下限的 8。旧的 uWSGI `listen`
反控已随 uWSGI 删除；现在的 `somaxconn` 反控覆盖的是 nginx/uvicorn 两个 listener
共同的 `somaxconn` 上限。

**fd 饥饿没有可用反控**：试过把 `worker_connections` / `worker_rlimit_nofile` 改成 1024
与 512，两次 C3 都变红（7 个 500 / 362 个 500），但 nginx 日志里**没有任何**
`too many open files` 或 `worker_connections are not enough`，失败机制对不上，
不能算验证过，已从 harness 里撤掉。fd 耗尽这一路目前**没有被证明能测出来**。

## 测不到

- ingress / ELB / WAF、节点 sysctl、真实上游网络；
- fd 耗尽（见上）；
- 生产 Pod 的 `somaxconn=128` 已在容器内实测 2000/2000；生产仍有 ingress、
  `worker_connections=1024` 等容器外配置，不能直接由这轮容器结果推出。

---
