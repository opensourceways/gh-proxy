# 性质（SPEC）

一条性质一节，四段式：**条件 / 假设 / 界限 / 结论**。
`scripts/formal_check.py` 读本文件的 `被建模文件` 与 `blob` 两行做 STALE 比对，
核对本文件的性质编号与脚本实现的编号一致，然后按共用界限枚举；结论由脚本打印，
不写回本文件（是否写回待定，见设计 §10）。

本文件是设计 D5 的**第一批性质**（2026-12-14 由 maintainer 签下入选标准与这一批）：
透传不变式——重写会动视图、响应构造与回源客户端，这四条是"改完之后悄悄少了一条
原来成立的行为"最直接的判据。

---

## 签下的一条与实现的对应

maintainer 签下的是**一条**性质，编号 **P-透传.1**，表述原文：

> 对界限内任意（上游状态码，上游头集合，上游 body），客户端收到的状态码与 body 字节和上游一致，
> 响应头包含上游全部头（Location 按 INT-06 改写），出站请求头等于客户端请求头去掉 Host。

实现按设计 D1（性质挂在意图号下，`P-<意图号>.<序号>`）拆成 4 条，对应关系：

| 签下的表述 | 实现编号 | 意图 |
|---|---|---|
| 客户端收到的状态码…和上游一致 | `P-04.2` | INT-04 |
| …与 body 字节和上游一致 | `P-09.1` | INT-09 |
| 响应头包含上游全部头（Location 按 INT-06 改写） | `P-09.2` | INT-09 |
| 出站请求头等于客户端请求头去掉 Host | `P-04.1` | INT-04 |

**一处偏离签下的表述，待确认**：`Location` 目前**不在界限内**（由 INT-06 的用例与改坏行覆盖），
而签下的表述写的是"Location 按 INT-06 改写"。把它放回界限需要建模第二种情况——上游 `Location`
不属于 GitHub 时 `proxy()` 会跟随一次，响应来自第二个上游，此时 `P-04.2` / `P-09.1` 里的"上游"
变成第二跳。这是范围变更，不该由实现单方面决定。

---

## 共用设定

- 模型：`scripts/formal_check.py`（有界枚举，不是定理证明；工具仍待定，见设计 D5）
- 被建模文件：`app/main.py`
- blob：`2b269845539a7e9e30fe10c87fe26c31d50c753e`
- 界限：上游状态码 ∈ {200, 206, 301, 302, 401, 403, 404, 500, 502}（9 种）
  × 上游头子集 ⊆ {`Content-Type`, `Set-Cookie`, `X-From`, `ETag`, `Cache-Control`,
  `WWW-Authenticate`}（2⁶ = 64 种）× 上游 body 长度 ∈ {0, 1, 8, 4096, 65536}（5 种）
  = **2880 组合**
- 假设：
  - 上游始终带 `Content-Length`，且等于 body 长度；
  - `Location` 不在界限内——它由 INT-06 的用例与改坏行覆盖；
  - "出站头"指应用传给 `requests` 的 `headers`，不含 urllib3 在传输层补的头（INT-14 另管）；
  - 客户端显式发送 4 个头（`X-Client-Probe`、`Accept`、`User-Agent`、`Accept-Encoding`），
    避免 `requests` 默认头不确定；不发送 hop-by-hop 头（如 `Connection`），因为 WSGI 服务器会剥掉；
  - 不建模：无 `Content-Length`（chunked）响应、并发、超时、真实上游；
  - **上游不可达时本性质不适用**：连接被拒 / 连接池满 / 超时都意味着没有上游响应，
    无从透传。该路径由 INT-12 覆盖（`tests/test_proxy.py::test_upstream_error_becomes_500_with_message`
    + 改坏行），当前行为是 500 + `server error <异常文本>`——不是透传。
    应用层每次调用 `requests.request()` 新建 Session，不共享连接池，所以不存在跨请求的池满；
    部署侧 listen 队列满（nginx 502）不在本仓库。
- 时限：单次枚举 120 秒（`--deadline` 可改）。

---

## P-04.1 出站请求头等于客户端请求头去掉 `Host`

- 意图：INT-04（透传保持状态码与上游头，剥掉客户端 `Host`）

### 条件

客户端发送 `X-Client-Probe`、`Accept`、`User-Agent`、`Accept-Encoding` 四个头；
请求路径 `/github.com/octocat/Hello-World/archive/master.zip`。

### 假设

见共用设定。"出站头"以应用传给 `requests` 的 `headers` 为准。

### 界限

共用界限（2880 组合）；本条只看应用传给上游的头集合。

### 结论

三态之一。违反时打印首个反例（哪个组合、缺了哪个头、或多了 `Host`）。

---

## P-04.2 响应状态码等于上游状态码

- 意图：INT-04

### 条件

上游返回界限内某个状态码。

### 假设

见共用设定。

### 界限

共用界限（2880 组合，覆盖 9 种状态码）。

### 结论

三态之一。违反时打印首个反例（上游状态码、客户端拿到的状态码）。

---

## P-09.1 响应 body 字节等于上游 body 字节

- 意图：INT-09（上游 HTTP 错误原样透传）

### 条件

上游返回界限内某个 body（0 / 1 / 8 / 4096 / 65536 字节，内容为 `x`）。

### 假设

见共用设定；body 经 `iter_content` 按块转发，不整体缓冲（INT-22 另管）。

### 界限

共用界限（2880 组合）。

### 结论

三态之一。违反时打印首个反例（上游长度、客户端拿到的长度与前若干字节）。

---

## P-09.2 响应头包含上游全部头

- 意图：INT-09

### 条件

上游返回界限内某个头子集（含 `Content-Length`）。

### 假设

见共用设定；`Location` 不在界限内。

### 界限

共用界限（2880 组合，覆盖 64 种头子集）。

### 结论

三态之一。违反时打印首个反例（缺哪个头、上游值、客户端值）。

---

## 上游不可达族（第二阶段）

「连接满 / 连不上」在应用层的形态：**没有上游响应**。这一族专门看护这条路径，
它不在透传族的界限里，但必须被看护——否则"连不上"会被实现成某种假透传。

- 模型：`scripts/formal_check.py` 第二阶段（真实异常，不造假异常类）
- 界限：失败形态 ∈ {`ConnectionError`（连接被拒）, `ReadTimeout`（上游静默）}
  × 请求路径 ∈ {archive, raw, info/refs}（3）× query 是否带 token ∈ {否, 是}（2）
  = **12 组合**
- 假设：上游调用抛异常即没有上游响应；`requests` 默认 `max_retries=0`，不重试；
  不建模：部分响应后中断、客户端断开、部署层 listen 队列（见下）。

## P-12.1 上游不可达时不产生假透传，且不回显客户端凭据

- 意图：INT-12（拿不到上游响应时由代理返回错误）、INT-17（凭据不进响应体与日志）

### 条件

上游调用抛出真实异常（用 `requests` 打一个本地不可达 / 静默端点取得，类型与文本都是真的）。

### 假设

见本族共用设定。

### 界限

本族界限（12 组合）。

### 结论

三态之一。违反时打印首个反例（失败形态、路径、状态码、body 片段）。

性质本身，对界限内每个组合：

1. 状态码 ∈ {500, 502}——代理自己产生的失败码，不是 2xx，也不是任何上游状态码；
2. 响应 body **不含**客户端 query 里的 token 值。

---

## 部署层：1000 并发 300s 内不许 502/500/504

Flask 层观察不到 nginx + uWSGI 的行为，这一层由容器级集成测试看护：
`.github/workflows/test.yaml` 的 `container` job（`docker build` 本仓库镜像 +
`scripts/container_check.py`）。假上游 `tests/integration/origin.py` 在容器内，
不需要真实出网。

### spec

1000 个并发请求、观察 300 秒，期间**不许出现 502 / 500 / 504**。排队等待可以，失败不行。

### 达成这个 spec 的配置（容器内实测通过）

| 项 | 值 | 镜像/生产原值 | 不改会怎样 |
|---|---|---|---|
| `UWSGI_LISTEN` | `1024` | 未设 → uWSGI 默认 100 | 队列满 → nginx `connect()` EAGAIN → 502 |
| `worker_connections` | `8192` | `1024` | 1000 客户端 + 1000 上游连接放不下 |
| `worker_processes` | `2`（按 CPU limit 钉住） | `1` | 单 worker 承载不了；`auto` 会取进程可见核数，生产 nproc=32 而 limit=2 |
| `worker_rlimit_nofile` | `16384` | 未设，容器 `ulimit -n` 1024 | fd 耗尽 |
| `uwsgi_read_timeout` | `360s` | 默认 `60s` | 排队请求 60s 后 504 |
| `uwsgi_send_timeout` | `360s` | 默认 `60s` | 同上 |
| 缓冲 | 64k / 8×64k / 128k | 生产同值 | 回退 4k 会吞状态码（#2478） |
| `net.core.somaxconn` | ≥ 1024 | 容器 4096；**生产 Pod 128** | `listen` 被静默截断 → 502 |
| 上游超时 | 不设 | 不设 | 设短了会让 worker 提前返回 500 |

前六项在仓库的 fixture 里：`tests/integration/nginx.main.conf`、
`tests/integration/nginx.prod.conf`、`scripts/container_check.py` 的 `PROD_ENV` 与 `--ulimit`；
容器另外按 `--cpus 2` 限流，与生产的 CPU limit 一致（2026-12-14 实测：`worker_processes 2` + `--cpus 2` 同样通过）。

### 断言与实跑（2026-12-14，容器内）

| 编号 | 断言 | 实跑 |
|---|---|---|
| C1 | 上游 404 + 约 5.5KB 响应头原样到客户端（#2478 回归） | 客户端 404，上游 19 个响应头 |
| C3 | 1000 并发、观察 300s，无 502/500/504；nginx 日志无队列满拒绝、无 fd 耗尽 | 1000 个全部 pending（客户端超时），`failed(11)=0`、`too many open files=0` |

### 生产还差三件事（容器测不到）

1. **生产 Pod `net.core.somaxconn=128`**：`UWSGI_LISTEN=1024` 会被静默截断成 128，
   队列照样满。它是 unsafe sysctl，要 kubelet `--allowed-unsafe-sysctls` 或 privileged initContainer。
2. **部署覆盖了容器 command**：生产的 `command` 直接跑 `/uwsgi-nginx-entrypoint.sh` +
   `cp … conf.d/nginx.conf` + `exec /start.sh`，**本仓库的 `entrypoint.sh` 不执行**，
   所以仓库提供的 `/app/nginx.conf`（主配置）不会生效；生产仍是镜像的
   `worker_processes 1` / `worker_connections 1024`。要改主配置得改部署。
3. **Pod 的 fd 上限**未核实（k8s 默认与节点有关），`worker_rlimit_nofile` 需要它够高。

ingress 侧 `proxy-read-timeout 3600` 已满足 5 分钟窗口。

---

## 结论三态与退出码

| 结论 | 含义 | 退出码 |
|---|---|---|
| violation | 界限内存在使某条性质为假的组合，打印反例 | 1 |
| stale | `app/main.py` 的 blob 与上面记录的不一致 | 2 |
| 界限内通过 | 2880 组合全部满足 | 0 |
| 无结论 | 超时没跑完 | 0，但打印告警（设计 §2.3 与 D4 对此不一致，见 §10） |
| config-error | 本文件缺 `被建模文件` / `blob`，或性质编号与脚本实现不一致 | 3 |
