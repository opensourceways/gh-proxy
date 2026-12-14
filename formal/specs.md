# 性质与验收（formal/specs.md）

这个文件有三部分，**跑在两个地方**，别混着读：

| 部分 | 内容 | 跑在哪 | 多久 |
|---|---|---|---|
| **A 应用层性质** | 透传族 4 条 + 上游不可达族 1 条 | `formal` job（`scripts/formal_check.py`） | 秒级 |
| **B 部署层验收** | 2000 并发的验收 spec、达成它的配置、实测与反控 | `container` job（`scripts/container_check.py`） | 约 9 分钟 |
| **C 部署容量模型** | 把 B 的 spec 变成配置上的可判定断言（P-DEP.1..3） | `formal` job 第三阶段 | 毫秒级 |

**规范性 vs 证据**：A、C 的「性质」与 B 的「spec」是**规范**，改它们要改代码或配置；
各节里的「实测」是**证据**，配置一变就得重跑。

`scripts/formal_check.py` 读本文件的 `被建模文件` 与 `blob` 两行做 STALE 比对，
核对本文件的性质编号与脚本实现的编号一致（顺序也要一致），然后按各族的界限枚举；
结论由脚本打印，不写回本文件（是否写回待定，见设计 §10）。

---

# A 应用层性质

A 族看的是 `app/main.py` 这一层：给定输入，客户端拿到什么。
模型是**有界枚举**，不是定理证明；验证工具仍未定（设计 D5）。

## A1 透传族

### 共用设定

- 模型：`scripts/formal_check.py` 第一阶段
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
    避免 `requests` 默认头不确定；不发送 hop-by-hop 头（如 `Connection`），WSGI 服务器会剥掉；
  - 不建模：无 `Content-Length`（chunked）响应、并发、超时、真实上游；
  - **上游不可达时本族不适用**：没有上游响应就无从透传，这条路径由 A2 看护；
  - 部署层（nginx/uWSGI）的队列与缓冲不在本族，由 B 看护。
- 时限：单次枚举 120 秒（`--deadline` 可改）。

## P-04.1 出站请求头等于客户端请求头去掉 `Host`

- 意图：INT-04

### 条件

客户端发送 `X-Client-Probe`、`Accept`、`User-Agent`、`Accept-Encoding` 四个头；
请求路径 `/github.com/octocat/Hello-World/archive/master.zip`。

### 假设

见 A1 共用设定。"出站头"以应用传给 `requests` 的 `headers` 为准。

### 界限

A1 共用界限（2880 组合）；本条只看应用传给上游的头集合。

### 结论

三态之一。违反时打印首个反例（哪个组合、缺了哪个头、或多了 `Host`）。

## P-04.2 响应状态码等于上游状态码

- 意图：INT-04

### 条件

上游返回界限内某个状态码。

### 假设

见 A1 共用设定。

### 界限

A1 共用界限（2880 组合，覆盖 9 种状态码）。

### 结论

三态之一。违反时打印首个反例（上游状态码、客户端拿到的状态码）。

## P-09.1 响应 body 字节等于上游 body 字节

- 意图：INT-09

### 条件

上游返回界限内某个 body（0 / 1 / 8 / 4096 / 65536 字节，内容为 `x`）。

### 假设

见 A1 共用设定；body 经 `iter_content` 按块转发，不整体缓冲（INT-22 另管）。

### 界限

A1 共用界限（2880 组合）。

### 结论

三态之一。违反时打印首个反例（上游长度、客户端拿到的长度与前若干字节）。

## P-09.2 响应头包含上游全部头

- 意图：INT-09

### 条件

上游返回界限内某个头子集（含 `Content-Length`）。

### 假设

见 A1 共用设定；`Location` 不在界限内。

### 界限

A1 共用界限（2880 组合，覆盖 64 种头子集）。

### 结论

三态之一。违反时打印首个反例（缺哪个头、上游值、客户端值）。

## A2 上游不可达族

「连接满 / 连不上」在应用层的形态是**没有上游响应**。这一族专门看护这条路径——
否则"连不上"会被实现成某种假透传。

- 模型：`scripts/formal_check.py` 第二阶段（异常用真实 `requests` 打本地不可达 / 静默端点取得，
  类型与文本都不造假）
- 界限：失败形态 ∈ {`ConnectionError`（连接被拒）, `ReadTimeout`（上游静默）}
  × 请求路径 ∈ {archive, raw, info/refs}（3）× query 是否带 token ∈ {否, 是}（2）
  = **12 组合**
- 假设：上游调用抛异常即没有上游响应；`requests` 默认 `max_retries=0`，不重试；
  不建模：部分响应后中断、客户端断开、部署层 listen 队列（见 B）。

## P-12.1 上游不可达时不产生假透传，且不回显客户端凭据

- 意图：INT-12、INT-17

### 条件

上游调用抛出真实异常。

### 假设

见 A2 共用设定。

### 界限

A2 界限（12 组合）。

### 结论

三态之一。违反时打印首个反例（失败形态、路径、状态码、body 片段）。

性质本身，对界限内每个组合：

1. 状态码 ∈ {500, 502}——代理自己产生的失败码，不是 2xx，也不是任何上游状态码；
2. 响应 body **不含**客户端 query 里的 token 值。

---

# B 部署层验收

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
C3 突发 2000 并发 → {'200': 2000}，耗时 523.3s
   nginx 日志：failed(11)=0、too many open files=0
   模型预测 ceil(2000/32) × 8 = 63 × 8 = 504s，偏差 +3.8%（容差 15%）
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
- 生产 Pod `somaxconn=128`：容器里的绿**不代表生产成立**，见 C 的 P-DEP.1。

---

# C 部署容量模型

B 的容器测试验的是**一点**（T=8s、somaxconn=4096）。这一族把 B 的 spec 变成
**配置上的可判定断言**，并枚举上游耗时给出容量边界——毫秒级，不需要 9 分钟的容器跑。

- 模型：`scripts/formal_check.py` 第三阶段（排队算术，不是仿真）
- 参数来源（不写死）：`scripts/container_check.py` 的 `PROD_ENV` / `BURST` / `ORIGIN_DELAY` /
  `CONSUME_WINDOW`，`tests/integration/nginx.prod.conf` 的 `uwsgi_read_timeout`，
  `net.core.somaxconn`（读 `/proc/sys/net/core/somaxconn`，可用环境变量 `SOMAXCONN` 覆盖，
  用来评估生产）
- 假设：worker 全被占满时按批处理，每批 W 个请求同时进行，批数 = `ceil(N/W)`；
  忽略 worker 扩缩容的过渡时间与响应体传输时间
- 界限：上游单请求耗时 T ∈ {1, …, 30} 秒

## P-DEP.1 队列不拒绝

- 意图：B spec 第一条（不许 502）

### 条件

N 个并发同时到达。

### 假设

见 C 共用设定。

### 界限

N 取配置值（2000）。

### 结论

`min(UWSGI_LISTEN, somaxconn) ≥ N`。内核会按 `somaxconn` 静默截断 backlog，
截断后队列满 → nginx `connect()` EAGAIN → 502。

## P-DEP.2 排队期间不 504

- 意图：B spec 第一条（不许 504）

### 条件

请求在 accept 队列里等待 worker。

### 假设

见 C 共用设定。

### 界限

T ∈ {1, …, 30} 秒。

### 结论

`uwsgi_read_timeout ≥ ceil(N/W) × T`（最大排队等待）。

## P-DEP.3 全部消化

- 意图：B spec 第二条（10 分钟内 2000 个全部完成）

### 条件

同 P-DEP.2。

### 假设

见 C 共用设定。

### 界限

T ∈ {1, …, 30} 秒。

### 结论

`ceil(N/W) × T ≤ D`（D = 600s）。

## 这条模型给出的可宣布结论

配置（N=2000、W=32、`UWSGI_LISTEN=2048`、`uwsgi_read_timeout=600s`）下：

- 批数 `ceil(2000/32) = 63`；排空 = 63 × S ≤ 600s → **S ≤ 9.52 秒**（脚本枚举整数 T，报 T ≤ 9）；
- `somaxconn=4096`（容器）：有效 backlog = 2048 ≥ 2000 → P-DEP.1 成立；
- `somaxconn=128`（生产 Pod）：有效 backlog = 128 < 2000 → **P-DEP.1 不成立**，spec 在生产不成立。

也就是：这条 spec 现在只在容器里成立；生产要成立，必须先把 `somaxconn` 抬到 ≥ 2048。
若要 S=15s 也成立，需要 `W ≥ ceil(2000×15/600) = 50` 个 worker（生产现在 32）。

---

# 结论三态与退出码

| 结论 | 含义 | 退出码 |
|---|---|---|
| violation | 界限内存在使某条性质为假的组合，打印反例 | 1 |
| stale | `app/main.py` 的 blob 与 A1 记录的不一致 | 2 |
| 界限内通过 | A1 2880 + A2 12 组合全部满足，且 C 的三条在配置点上成立 | 0 |
| 无结论 | 超时没跑完 | 0，但打印告警（设计 §2.3 与 D4 对此不一致，见 §10） |
| config-error | 本文件缺 `被建模文件` / `blob`，或性质编号与脚本实现不一致 | 3 |

---

# 附录：签下的一条与实现的对应

maintainer 签下的是**一条**性质，编号 **P-透传.1**，表述原文：

> 对界限内任意（上游状态码，上游头集合，上游 body），客户端收到的状态码与 body 字节和上游一致，
> 响应头包含上游全部头（Location 按 INT-06 改写），出站请求头等于客户端请求头去掉 Host。

实现按设计 D1（性质挂在意图号下，`P-<意图号>.<序号>`）拆成 4 条：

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
