# 部署层验收（tests/integration/ACCEPTANCE.md）

这份是**集成测试的验收标准**，不是形式化性质：它由 `container` job
（`docker build` 本仓库镜像 + `scripts/container_check.py`）验证，跑一次约 9 分钟。
形式化性质与容量模型在 `doc/specs.md`。

Flask 层观察不到 nginx + uWSGI，这一层由容器级集成测试看护：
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
| `UWSGI_LISTEN` | `2048` | 未设 → uWSGI 默认 100 | 队列满 → 502 |
| `worker_connections` | `8192` | `1024` | 2000 客户端 + 2000 上游放不下 |
| `worker_processes` | `2`（按 CPU limit 钉住） | `1` | `auto` 取进程可见核数，生产 nproc=32 而 limit=2 |
| `worker_rlimit_nofile` | `16384` | 未设，容器 `ulimit -n` 1024 | fd 耗尽 |
| `uwsgi_read_timeout` | `600s` | 默认 `60s` | 排队请求 504 |
| `uwsgi_send_timeout` | `600s` | 默认 `60s` | 同上 |
| 缓冲 | 64k / 8×64k / 128k | 生产同值 | 回退 4k 会吞状态码（#2478） |
| `net.core.somaxconn` | ≥ 2048 | 容器 4096；**生产 Pod 128** | `listen` 被静默截断 → 502 |
| 上游超时 | 不设 | 不设 | 设短了 worker 会提前 500 |

前六项在仓库 fixture 里（`tests/integration/nginx.main.conf`、`nginx.prod.conf`、
`scripts/container_check.py` 的 `PROD_ENV`）；容器另外 `--ulimit nofile=16384:16384`、`--cpus 2`。

## 实测（2026-12-14，N=2000、S=8s）

```
C1 上游 404 + 约 5.5KB 响应头 → 客户端 404（19 个响应头）
C3 突发 2000 并发 → {'200': 2000}，耗时 22.0s（ASGI：K=2000，无排队）
   nginx 日志：failed(11)=0、too many open files=0
   模型预测 ceil(2000/2000) × 8 = 8s（批数=1，无排队）；实测 22s 多出的是建连与调度开销，
   模型里没有这一项，所以批数为 1 时只查「实测 ≥ 上游耗时」这条下界
```

C3 同时断言「实测排空时间与模型预测的偏差 ≤ 15%」——模型错了这条就红。

## 反向对照（证明这条测试会红）

改坏一处配置，C3 必须变红；不红就说明这条测试不能当证据用。

| 反控 | 改坏什么 | 实测结果 | 机制对得上？ |
|---|---|---|---|
| `listen` | `UWSGI_LISTEN=100` | 1883 个 502、117 个 200，50.7s；nginx 日志 `failed(11)` 1883 次 | ✅ 队列满 → 502 |
| `read_timeout` | `uwsgi_read_timeout 60s` | 1839 个 504、161 个 200，65.5s | ✅ 排队超时 → 504 |

（两条都在 N=2000、S=8s 下重跑过。）

**fd 饥饿没有可用反控**：试过把 `worker_connections` / `worker_rlimit_nofile` 改成 1024
与 512，两次 C3 都变红（7 个 500 / 362 个 500），但 nginx 日志里**没有任何**
`too many open files` 或 `worker_connections are not enough`，失败机制对不上，
不能算验证过，已从 harness 里撤掉。fd 耗尽这一路目前**没有被证明能测出来**。

## 测不到

- ingress / ELB / WAF、节点 sysctl、真实上游网络；
- fd 耗尽（见上）；
- 生产 Pod `somaxconn=128`：容器里的绿**不代表生产成立**，见 `doc/specs.md` 的 S3-01。

---
