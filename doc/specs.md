# 规约（doc/specs.md）

本文件是**五条 spec** 的清单：每条下面列它管哪些性质、每条性质现在有什么判据、还缺什么。

被建模的性质在这里写四段（条件 / 假设 / 界限 / 断言）；单点性质与穷举矩阵的性质
只写在用例上方那一行
`# 性质：<编号> <一句话>`，不在这里展开。模型代码在 `formal/`，入口是
`scripts/formal_check.py`；部署层的集成验收标准见 `tests/integration/ACCEPTANCE.md`。

**编号规则**：`<spec 号>-<两位序号>`，例如 `S1-01`。编号只是标识，没有语义。

`scripts/formal_check.py` 读本文件的 `被建模文件` / `blob` 配对做 STALE 比对（`app/main.py` 与 `app/asgi.py`），
核对本文件的 `## <编号>` 顺序与 `formal/spec.py` 实现的顺序一致，然后按各族的界限枚举；
结论由脚本打印进 CI 日志与 job summary，**不写回本文件**（设计 D4 已定：本文件只放声明式输入）。

**已知缺口**：STALE 只覆盖 `app/main.py` 与 `app/asgi.py` 的 blob；TLA 模型/配置不在 STALE 里。
部署参数由 `capacity.py` 从 `tests/integration/nginx.prod.conf`、
`start.sh` 与 `scripts/container_check.py` 直接读取，不复制后漂移。真正的风险是**架构漂移**
（uWSGI → ASGI 已发生，公式里的槽位 K 与 nginx 连接限制要人复审）。

---

# 五条 spec

| spec | 承诺 | 性质数 | 现在守得住吗 |
|---|---|---|---|
| **S1 代理语义与等价性** | 重写后必须原样保住 | 22 | 部分：4 条有穷举矩阵，其余只有用例；15 条没有改坏行 |
| **S2 白名单、证书校验、凭据不外泄** | 同名 | 9 | 白名单与证书守得住；凭据的响应体 / 响应头 / stderr 有判据，nginx 访问日志没有 |
| **S3 突发容量（2000 并发）** | 2000 个同时到达，300s 内无 502/500/504，600s 内全部完成 | 3 | 容器里成立（K=2000 → 1 批 × 8s ≈ 8s；闭式解由 Z3 复核） |
| **S4 持续 200 QPS** | 200 QPS × 60 秒不出现 502/500/504，全部请求完成 | 1 | 容器 C7：12000/12000 成功、60.4s、198.7 QPS |
| **S5 上游占用有上界** | 上游挂住或涓流时槽位不会被永久占住 | 3 | S5-01 / S5-02 / S5-03 在 ASGI 模型里都成立（超时 + 低速 + 槽位上限） |

## S1 代理语义与等价性（重写后必须原样保住）

| 编号 | 性质 | 判据 |
|---|---|---|
| S1-01 | 出站请求头等于客户端请求头去掉 `Host` | 穷举矩阵（6 客户端变体 + 5760 组合，`tests/test_passthrough_matrix.py`）+ 用例 + 改坏行 |
| S1-02 | 响应状态码等于上游状态码 | 穷举矩阵 + 用例 |
| S1-03 | 响应 body 字节等于上游 body 字节 | 穷举矩阵（比原始字节）+ 用例 |
| S1-04 | 响应头不多不少：含上游全部头，且不多出上游没有的头 | 穷举矩阵 + 用例 |
| S1-05 | query string 原样带到上游 | 用例 |
| S1-06 | 上游 `Location` 指回 GitHub 时改写成 `/`+URL | 用例 + 改坏行 |
| S1-07 | 上游 `Location` 指向站外时跟随一次 | 用例 |
| S1-08 | jsdelivr 模式下 blob 改写成 `@` 形态并指向 cdn.jsdelivr.net | 用例 + 改坏行 |
| S1-09 | jsdelivr 模式下 raw 指向 cdn.jsdelivr.net 并保留 `@ref` | 用例 |
| S1-10 | 上游 `Content-Length` 超过大小上限时 302 到上游 | 用例 + 改坏行 |
| S1-11 | 上游 4xx/5xx 的状态、body、头原样给客户端，不猜状态码 | 用例 |
| S1-12 | `GET /` 返回落地页 | 用例 |
| S1-13 | `GET /?q=<url>` 302 到 `/<url>` | 用例 |
| S1-14 | `/favicon.ico` 返回图标 | 用例 |
| S1-15 | 流按分块大小切片（Flask 兼容层的 `iter_content`；ASGI 由 S1-22 覆盖流式转发） | 用例（仅 Flask） |
| S1-16 | 已消费的流再读抛错，不静默返回空（Flask 兼容层 `iter_content`） | 用例（仅 Flask） |
| S1-17 | 真实上游不存在的仓库在 `info/refs` 上返回 401 | 在线用例 |
| S1-18 | 真实上游 raw 路径不存在时返回 404 | 在线用例 |
| S1-19 | 真实上游已知 raw 文件原样返回 | 在线用例 |
| S1-20 | 回源请求不补客户端库的默认头（requests / httpx） | 用例 + 改坏行 |
| S1-21 | `https://` 被折叠成 `https:/` 后仍还原再回源 | 用例 + 改坏行 |
| S1-22 | 响应体按块转发，不整体缓冲 | 用例 + 改坏行 |

**缺什么**：没有重写前后的行为基线；22 条里 15 条没有改坏行（把代码改坏它们不会变红）。

## S2 白名单、证书校验、凭据不外泄

| 编号 | 性质 | 判据 |
|---|---|---|
| S2-01 | 只接受 GitHub 的五类已知路径形态，author/repo 解析正确 | 用例 |
| S2-02 | 站外域、缺 repo、纯 host 一律不匹配 | 用例 |
| S2-03 | 不匹配的路径返回 403 `Invalid input.`，不进代理 | 用例 |
| S2-04 | 黑名单精确命中返回 403 且不进代理 | 用例 + 改坏行 |
| S2-05 | 黑名单支持 `*/repo` 通配命中 | 用例 |
| S2-06 | 白名单未命中返回 403 | 用例 |
| S2-07 | pass_list 命中只做 302，不发起上游请求 | 用例 |
| S2-08 | 回源不传 `verify=False`，证书校验保持开启 | 用例 + 改坏行 |
| S2-09 | 上游不可达时返回代理失败码，且凭据不出现在响应体、响应头、stderr | 穷举矩阵（36 组合，`tests/test_unreachable_matrix.py`）+ 用例 + 改坏行 |

**缺什么**：nginx 访问日志一侧没有判据——镜像主配置 `log_format main` 含 `"$request"`、
`access_log /var/log/nginx/access.log main;`，query 里的 token 会进访问日志；要修得改部署侧 nginx。

## S3 突发容量（2000 并发）

| 编号 | 性质 | 判据 |
|---|---|---|
| S3-01 | 两个 listener 的 effective backlog ≥ 64（C3 实测下限，不要求 ≥N）：`min(nginx listen backlog, somaxconn)` 与 `min(uvicorn --backlog, somaxconn)` | 容量模型 + 容器验收 |
| S3-02 | 排队期间不 504：`proxy_read_timeout ≥ ceil(N/K) × T` | 容量模型 + 容器验收；余量由 Z3 复核 |
| S3-03 | 全部消化：`批数 × (T + c) ≤ D`，K 为并发槽位（`GH_PROXY_MAX_INFLIGHT`） | 容量模型 + 容器验收；**闭式解，Z3 对 ∀T、∀c 复核** |

### 两组配置的证出结果（2026-12-15）

| 配置 | 批数 | 证出的上界 | 开销预算 | 结论 |
|---|---|---|---|---|
| 容器判定用：K=2000、`proxy_read_timeout` 600s、nginx backlog 2048、uvicorn backlog 2048 | 1 | `1×T ≤ 600 ⟺ T ≤ 600` | 无（无排队） | 成立（T=8 时排空 8s） |
| 生产默认：K=2000、`proxy_read_timeout` 60s（nginx 默认） | 1 | `1×T ≤ 60 ⟺ T ≤ 60` | 无（无排队） | 成立（上游 8s ≪ 60s）；`somaxconn 128` 满足 S3-01 下限 64 |

也就是：验收用的「2000 并发、上游 8 秒、600 秒内排完」在 **K=2000 槽位**下成立
（批数 = 1，模型排空 8s；容器实测 2000/2000、22.0s，多出的是建连与调度开销）。
生产 Pod 实测（2026-12-15）：`somaxconn 128` 会把两个 listener 的 effective backlog
都截成 128，但仍高于 S3-01 的实测下限 64，**S3-01 本身达标**；`worker_connections 1024`
（2000 客户端 + 2000 上游放不下）、生产 nginx `listen 80;` 默认 511、nginx 默认读超时
60s、`worker_processes 1` 仍要在部署侧抬。`uvicorn --backlog 2048` 在 `start.sh` 显式设置。

单组配置可以用 CLI 直接判（`--slots` 也可写 `--workers`）：

```bash
python scripts/formal_check.py --slots 2000 --read-timeout 60 \
    --somaxconn 128 --listen 511 --uvicorn-backlog 2048 \
    --connections 1024 --upstream 8
# → S3 判定：不成立（连接数 1024 < 2×2000；effective backlog 128/128 已满足下限 64）
```

**缺什么**：模型没算 nginx 的 `worker_rlimit_nofile`；生产 Pod 实测 `worker_processes 1`、
`worker_connections 1024`，2000 并发在连接数上放不下，要改部署侧。
S3-01 的 `somaxconn 128` 已满足下限 64。活性（槽位会不会被永久占住）不在本族，见 S5。

## S4 持续 200 QPS

| 编号 | 性质 | 判据 | 现在 |
|---|---|---|---|
| S4-01 | 以 200 QPS 持续 60 秒（12000 个请求）不出现 502/500/504，全部请求完成 | 容器 C7（`tests/integration/qps.py`） | 成立：12000/12000 成功、60.4s、198.7 QPS |

- **条件**：Q=200 QPS 持续 60 秒，共 12000 个请求；假上游 `fast` 路由固定 0.3 秒延迟
  （≈生产 p50 0.325s）。
- **假设**：不模拟真实 GitHub 的限流与抖动；客户端超时 20 秒；只断言状态码与完成时间，
  不断言 p99 延迟。
- **界限**：Q=200、D=60s、上游延迟 0.3s。
- **断言**：无 502/500/504/503，无非 HTTP 结果；完成时间 ≤ 90 秒；实际吞吐 ≥ 目标的 95%。
- **容量算术**：200 QPS × 0.3s ≈ 60 并发（生产 p99 1.128s × 200 ≈ 226），远小于 K=2000；
  但生产还受 `worker_connections 1024` 限制。
- **缺什么**：真实上游链路与生产 Pod 的 200 QPS 回放（线上实测平均只有 5.13 QPS、
  峰值约 9.5 QPS）；本 spec 是容器内的回归门禁。

## S5 上游占用有上界

- 被建模文件：`app/asgi.py`
- blob：`5aabb3d9582936bc212b0c771d4e6345d4d8641a`

| 编号 | 性质 | 判据 | 现在 |
|---|---|---|---|
| S5-01 | 凡被占用的槽位，最终都会释放 | TLA+ 模型检测（`formal/tla/GhProxyAsync.tla`） | 成立（超时 + 速率下限 + 断开取消） |
| S5-02 | 每个请求最终都有结果：成功 / 代理失败 / 客户端 504 / 客户端断开 | 同上 | 成立 |
| S5-03 | 同时在途的代理请求数不超过 K，超限立即 503 | `GH_PROXY_MAX_INFLIGHT`（默认 2000）+ `tests/test_asgi.py` | 成立（K 低于并发数时快速失败） |

两条活性分开写是因为真实事故的形态是：**客户端全都拿到 504，槽位却全卡死**。
只写「请求最终有结果」会漏掉事故（nginx 的 60s 会替它满足）；只写「槽位释放」又说不清
客户端到底怎么了。所以模型里同时建了 nginx 60s 那一层（`ClientTimeout` 动作：客户端 504、
槽位不释放），以及涓流层（`SlowFlow`：上游有字节但极慢，读超时抓不到）。

模型检测跑 `scripts/tla_check.py`，每份配置都有**必须出现**与**不许出现**的判定：

| 模型 | 配置 | 建模的行为 | 期望 |
|---|---|---|---|
| Async | `async.cfg` | 槽位上限 + 超时 + 取消 + 速率下限 | `CapInvariant` / `AllAnswered` / `SlotRelease` 都成立 |
| Async | `stuck.cfg` | 无超时、不能取消、无速率下限 | `SlotRelease` 必被违反；`AllAnswered` 必须成立 |
| Async | `trickle.cfg` | 读超时开着，但上游涓流、无速率下限 | `SlotRelease` 必被违反；`AllAnswered` 必须成立 |
| Async | `trickle_ok.cfg` | 同上但打开速率下限 | 通过（涓流被中断） |
| Async | `nocap.cfg` | 不设上限 | 通过（`CapInvariant` 在不设上限时没有内容） |

`trickle.cfg` 与 `trickle_ok.cfg` 是 §4.1 的形式化判据：**读超时是「两次读之间」的窗口，
每 30s 1 字节永远不会触发；只有速率下限能让槽位归还**。

G5 的内存/fd 另有一份抽象模型 `GhProxyStreaming.tla`（streaming.cfg / buffer_all.cfg）：
每请求最多持有一个 chunk 缓冲、每个在途请求一条上游连接，内存与 fd 的界不随 body 长度增长；
`buffer_all.cfg` 是反控（整体读入内存），`Safety` 必被违反。真实 826MB 响应的 RSS/fd
由容器 C5 实测。

`S5-01` 的写法有过一次教训：最初写成 `<>(inFlight = {})`，初始状态 `inFlight` 就是空的，
第一步就成立，永远绿——空真。改成「凡占用过 → 最终不再占用」之后才真的会红。

**实现层实测**（`tests/test_asgi.py` + 容器 C5/C6）：低速默认 `1MiB/s` 持续 `60s`
（`GH_PROXY_LOW_SPEED_LIMIT` / `GH_PROXY_LOW_SPEED_TIME`，对齐 git-cdn 的 lowSpeed 口径）；
总时长上限默认关闭（`GH_PROXY_MAX_DURATION=0`，设计不建议单一总时长）；C5 量到 826MB 响应下
RSS 40.1→40.7MB、fd 7→9；C6 涓流 60.1s 被中断、后续请求 200。

**缺什么**：G5 的 TLA 模型是抽象的（chunk 单位、不建模真实字节数），真实 RSS / fd 由容器 C5 实测；部署侧
（`ascend-ci-deployment` 的 nginx.conf 与 server-deployment）还没切到 `proxy_pass` / uvicorn。

---

# 有界穷举矩阵与被建模的性质

**S1 与 S2-09 不是形式化验证**：它们是把真实实现起起来、在有限输入上穷举的测试，
放在 `tests/test_passthrough_matrix.py`（5760 + 6 组合）、`tests/test_unreachable_matrix.py`
（36 组合）与 `tests/test_asgi_matrix.py`（对 ASGI 版的同一批组合），跑在 pytest job。
只在枚举到的点上给结论。

被形式化方法处理过的只有两处，但分量差很远：

- **S3 的容量上界**：线性算术的**闭式解**（`批数 = ceil(N/K)`，`T 上界 = 窗口 // 批数`）。
  `formal/proof.py` 用 Z3 对 ∀T、∀c 复核这三条式子——**命题是平凡的**，价值在「公式与配置一致」，
  不在证明难度。一个除法不该被包装成这套设计的卖点。
- **S5 的活性**（TLA+ 模型检测）：无限多种交错顺序里找环，枚举与闭式解都给不出结论，
  这才是真正需要形式化方法的地方。
下面 S1/S2 的四段保留为矩阵的规格说明，标题是 `###`——不会被当成被建模的性质。
S1 与 S2-09 是**直接打在真实实现上的有界穷举**：`tests/test_passthrough_matrix.py`（Flask 版 `app/main.py`）
与 `tests/test_asgi_matrix.py`（ASGI 版 `app/asgi.py`），不是抽象模型；只有部署容量族是解析模型（排队算术）。

## 透传族共用设定（S1-01 … S1-04）

- 测试（不是模型）：`tests/test_passthrough_matrix.py`（Flask）/ `tests/test_asgi_matrix.py`（ASGI）
- 被建模文件：`app/main.py`
- blob：`b8f215e487f2bceef96158725a4dda62d776680c`
- 界限：上游状态码 ∈ {200, 206, 301, 302, 401, 403, 404, 500, 502}（9 种）
  × 上游头子集 ⊆ {`Content-Type`, `Set-Cookie`, `X-From`, `ETag`, `Cache-Control`,
  `WWW-Authenticate`, `Content-Encoding`}（2⁷ = 128 种）× 上游 body 长度 ∈ {0, 1, 8, 4096, 65536}（5 种）
  = **5760 组合**；另加 **6 个客户端变体**（见 S1-01）
- body 内容：确定性二进制，种子含 `\x00`、`\r\n` 与非法 UTF-8（`\xff\xfe`），
  能抓到重排、编码损坏、误解压；全 `x` 的 body 抓不到这些
- 假设：
  - 上游始终带 `Content-Length`，且等于 body 长度；
  - `Location` 不在界限内——它由 S1-06 / S1-07 的用例与改坏行覆盖；
  - "出站头"指应用传给 `requests` 的 `headers`，不含 urllib3 在传输层补的头（S1-20 另管）；
  - 框架自己加的响应头（`Server`、`Date`、`Connection`，以及上游没给 `Content-Type` 时的默认值）
    不算「多出来的上游头」；
  - 上游头子集含 `Content-Encoding: gzip`（body 不真压缩）；S1-03 比原始字节，
    不受客户端库透明解压影响——重写换 httpx / aiohttp 时最容易出的就是这一类；
  - 不建模：无 `Content-Length`（chunked）响应、并发、超时、真实上游；
  - **多值响应头（如两个 `Set-Cookie`）不在界限内**：`requests` 的响应头模型本身会合并多值，
    要测它得绕过 `requests` 的响应对象；
  - **上游不可达时本族不适用**：没有上游响应就无从透传，这条路径由 S2-09 看护；
  - 部署层（nginx → uvicorn）的队列与缓冲不在本族，由 S3 与 `tests/integration/ACCEPTANCE.md` 看护。


### S1-01 出站请求头等于客户端请求头去掉 `Host`

### 条件

客户端变体 6 个（出站头在应用拿到上游响应**之前**就构造好，5760 组合对这条性质没有多样性）：

1. `GET` 归档路径 + 4 个基础头
2. `GET` + `Authorization: Bearer`
3. `GET` + `Range`
4. `GET` + `If-None-Match`
5. `GET` + 小写 `host` 头
6. `POST` `git-upload-pack` 路径 + `Content-Type`

### 假设

见透传族共用设定。"出站头"以应用传给 `requests` 的 `headers` 为准。

### 界限

6 个客户端变体；透传族 5760 组合也跑这条断言，但它们对这条性质没有额外多样性。

### 断言

出站头里没有 `Host`（大小写不敏感）；客户端发的每个头都以原值出现在出站头里。

### S1-02 响应状态码等于上游状态码

### 条件

上游返回界限内某个状态码。

### 假设

见透传族共用设定。

### 界限

透传族共用界限（5760 组合，覆盖 9 种状态码）。

### 断言

客户端拿到的状态码等于上游状态码。

### S1-03 响应 body 字节等于上游 body 字节

### 条件

上游返回界限内某个 body（0 / 1 / 8 / 4096 / 65536 字节，确定性二进制）。

### 假设

见透传族共用设定；body 经 `iter_content` 按块转发，不整体缓冲（S1-22 另管）。

### 界限

透传族共用界限（5760 组合）。

### 断言

客户端拿到的**原始字节**（不做 `Content-Encoding` 解压）与上游逐字节相同——
客户端库会透明解压，`resp.content` 不是代理实际发出的字节。

### S1-04 响应头不多不少

### 条件

上游返回界限内某个头子集（含 `Content-Length`）。

### 假设

见透传族共用设定；`Location` 不在界限内；框架头白名单见共用设定。

### 界限

透传族共用界限（5760 组合，覆盖 128 种头子集）。

### 断言

上游的每个头都以原值出现在客户端响应里；客户端响应里不多出上游没有的头（框架头除外）。

## 上游不可达族共用设定（S2-09）

「连接满 / 连不上」在应用层的形态是**没有上游响应**。这一族专门看护这条路径——
否则"连不上"会被实现成某种假透传。

- 测试（不是模型）：`tests/test_unreachable_matrix.py`（异常用真实 `requests` 打本地不可达 /
  静默端点取得，类型与文本都不造假）
- 界限：失败形态 ∈ {`ConnectionError`（连接被拒）, `ReadTimeout`（上游静默）}
  × 请求路径 ∈ {archive, raw, info/refs}（3）× query 是否带 token ∈ {否, 是}（2）
  × 凭据形态 ∈ {无, `Authorization: Bearer`, `Authorization: Basic`}（3）
  = **36 组合**
- 假设：上游调用抛异常即没有上游响应；`requests` 默认 `max_retries=0`，不重试；
  不建模：部分响应后中断、客户端断开、部署层 listen 队列（见 S3）。
- **生产前提未核实**：`app/main.py` 的回源调用**没有 timeout**，所以生产里 `ReadTimeout`
  只能由内核 / TLS 层产生。本族验的是「一旦上游调用抛 `ReadTimeout`，代理怎么做」，
  不是「生产会出现 `ReadTimeout`」——后者要等回源超时落地（backlog#3376）。

### S2-09 上游不可达时不产生假透传，且不外泄客户端凭据

### 条件

上游调用抛出真实异常；客户端可能带 query token、`Authorization: Bearer` 或 `Authorization: Basic`。

### 假设

见上游不可达族共用设定。

### 界限

上游不可达族界限（36 组合）。

### 断言

对界限内每个组合：

1. 状态码 ∈ {500, 502}——代理自己产生的失败码，不是 2xx，也不是任何上游状态码；
2. 客户端带来的凭据（token 值、Basic 的 base64 串、userinfo）不出现在响应 body、任何响应头、stderr 里。
   body 保留可读信息（异常类型 + 脱敏后的文本），但脱敏是事后擦除——规则漏一种就漏一种，
   `tests/test_proxy.py::test_error_detail_redacts_every_credential_shape` 逐形态钉住已知形状。

---

# 部署容量族（S3-01 … S3-03）

容器测试（`tests/integration/ACCEPTANCE.md`）验的是**一点**（T=8s、容器 profile）。这一族把那份
spec 变成**配置上的可判定断言**，并枚举上游耗时给出容量边界——毫秒级，不需要 9 分钟的容器跑。

- 模型：`formal/capacity.py`（排队算术，不是仿真）
- **K 的口径**：并发槽位 = `GH_PROXY_MAX_INFLIGHT`（默认 2000 = 突发验收的并发数）。
  切到 ASGI 后没有 worker，一个协程占一个槽位，挂起时不占线程；上限低于 2000 时，
  突发里超出的请求会直接 503（S5-03 的快速失败），「2000 个全部完成」就不成立。
- 参数来源（不写死）：`scripts/container_check.py` 的 `PROD_ENV` / `BURST` / `ORIGIN_DELAY` /
  `CONSUME_WINDOW`，`tests/integration/nginx.prod.conf` 的 `proxy_read_timeout` 与
  `listen backlog`，`start.sh` 的 uvicorn `--backlog`
- `somaxconn` / 两个 listener 的 backlog 钉成显式值，**不读宿主机 `/proc`**（CI 结论不能因为 runner 镜像换默认
  sysctl 而变红变绿）：容器 profile = 4096（判定用），生产 profile = 128（只打印）；
  环境变量 `SOMAXCONN` 可覆盖容器 profile 做临时评估
- 假设：并发超过槽位 K 时按批处理，每批 K 个请求同时进行，批数 = `ceil(N/K)`；
  忽略建连与调度开销（容器实测 C3 22.0s vs 模型 8s，见 ACCEPTANCE.md）
- 界限：上游单请求耗时 **T ≥ 0 全量**（闭式解给出上界，`formal/proof.py` 用 Z3 对 ∀T 量化复核），
  不再枚举 1..30——枚举只是抽样，证明才覆盖任意大的 T
- 可宣布的容量边界由 `formal_check.py` 打印（批数、最大排队等待、排空、Z3 证出的上界、
  两个 profile 的结论），**不在本文件写死**——写死会随配置漂移而静默过期

## S3-01 队列不拒绝

### 条件

N 个并发同时到达。

### 假设

见部署容量族共用设定。

### 界限

N=2000；effective backlog 下限取 C3 实测值 **64**（2026-12-16 本地容器：
`somaxconn=8` 出现 502/500，`64` 与 `128` 均为 2000/2000；`32` 重复实跑既有
502/500 也有 2000/2000，未作为稳定下限）。somaxconn 取容器 profile；两个 backlog
分别取 nginx `listen ... backlog=` 与 uvicorn `--backlog`。

### 断言

`effective backlog = min(listen backlog, somaxconn)`，两条 listener 都要满足：

```
min(nginx :80   listen backlog, somaxconn) ≥ 64
min(uvicorn :8000 --backlog,    somaxconn) ≥ 64
```

内核会按 `somaxconn` 静默截断每个 listen socket 的 backlog。nginx :80 的队列满时，
客户端 SYN 会被丢弃/重试；uvicorn :8000 的队列满时，nginx 回源连接失败/被重置 →
502。应用层 `GH_PROXY_MAX_INFLIGHT`
在 accept 之后，管不到这两个队列。

**下限为什么不是 N**：2000 是并发请求数，不是 accept 队列里同时排队的连接数；
ASGI 的 nginx/uvicorn accept 很快，`somaxconn=128` 仍能 2000/2000。原先把
`min(backlog, somaxconn) ≥ N` 当成必要条件，C3 负控证明那是过强的约束，现已降到
实测下限 64。生产 Pod 的 `somaxconn=128`（两个 listener 的 effective backlog 都是 128）
因此满足 S3-01。

## S3-02 排队期间不 504

### 条件

请求在 accept 队列里等待槽位。

### 假设

见部署容量族共用设定。

### 界限

T ∈ {1, …, 30} 秒。

### 断言

`proxy_read_timeout ≥ ceil(N/K) × T`（最大排队等待）。

## S3-03 全部消化

### 条件

同 S3-02。

### 假设

见部署容量族共用设定。

### 界限

T ≥ 0 全量（Z3 量化）。

### 断言

`批数 × (T + c) ≤ D`，其中 c 是每请求的代理开销（建连、转发、nginx 一圈）。

`c` **不是常数**，它随响应大小与客户端读速变化，所以模型把它当成一个只知上界的量，
和 T 一起做全量量化。可宣布的结论是：

> K=2000 时批数 = 1：`T + c ≤ 600` 秒；容器 C3 实测排空 22.0s（上游 8s，c≈14s）。
> K=256 时批数 = 8：`8×(T + c) ≤ 600`，上游 8 秒要求 c ≤ 67 秒。

复核（Z3，`formal/proof.py`）：四条量词命题，`unsat` 才算复核通过，`unknown` 按无结论处理
（退出 3）。实测排空以 `MEASURED_DRAIN_SECONDS = 22.0` 记录（C3，N=2000、上游 8s、批数 1）；
`formal_check.py` 检查它落在 `[批数×上游耗时, limit]`（此处 `[8s, 600s]`）内，
并打印每请求开销 ≈14s。

---

# 结论三态与退出码

| 结论 | 含义 | 退出码 |
|---|---|---|
| violation | 界限内存在使某条性质为假的组合，打印反例 | 1 |
| stale | `app/main.py` 的 blob 与本文件记录的不一致（穷举矩阵的规格也会受影响） | 2 |
| 界限内通过 | 部署容量三条在容器 profile 上成立，且 Z3 的四条定理全部 `unsat`（证出）；穷举矩阵在 pytest job 里另外判定 | 0 |
| 无结论 | Z3 返回 `unknown`（没证出来） | 3（拦合并） |
| config-error | 本文件缺 `被建模文件` / `blob`（或两者数量不等），或性质编号与模型实现不一致 | 4 |

---

# 附录：签下的一条与实现的对应

maintainer 签下的是**一条**性质，编号 **P-透传.1**，表述原文：

> 对界限内任意（上游状态码，上游头集合，上游 body），客户端收到的状态码与 body 字节和上游一致，
> 响应头包含上游全部头（Location 按 INT-06 改写），出站请求头等于客户端请求头去掉 Host。

（原文里的 INT-06 指现在的 S1-06；INT 编号已随意图台账删除。）

实现按设计 D1 拆成 4 条：

| 签下的表述 | 实现编号 |
|---|---|
| 客户端收到的状态码…和上游一致 | `S1-02` |
| …与 body 字节和上游一致 | `S1-03` |
| 响应头包含上游全部头（`Location` 除外） | `S1-04` |
| 出站请求头等于客户端请求头去掉 Host | `S1-01` |

**已定（2026-12-14）：正式修订签下的表述**——`Location` **不在界限内**，由 S1-06 / S1-07 的用例与
改坏行覆盖；签下的表述相应改为「响应头包含上游全部头（`Location` 除外）」。理由：把 `Location`
放回界限要建模第二种情况——上游 `Location` 不属于 GitHub 时 `proxy()` 会跟随一次，响应来自第二个
上游，此时 `S1-02` / `S1-03` 里的"上游"变成第二跳；那是另一条性质，不在 D5 签下的范围内。

---

# 附录：预埋退化的敏感度验证（2026-12-14 实跑）

在 `app/main.py` 里逐个预埋退化、更新 blob 后跑 `formal_check.py`，确认对应的性质变红：

| 预埋的退化 | 变红的性质 |
|---|---|
| 去掉 `r_headers.pop('Host')` | S1-01 |
| `iter_content` 把 body 整体倒序 | S1-03（全 `x` 的旧 body 抓不到，二进制 body 能抓到） |
| 响应多带一个 `X-Leak` 头 | S1-04 |
| 兜底分支把 `request.headers` 拼进 body | S2-09 |
| stderr 写 `str(e)` 而不是异常类型 | S2-09 |

五个都变红，还原后 `bounded-pass`（5802 组合）。这是 D12 要的前瞻性敏感度验证。

---

# 附录：S3 的 Z3 复核输出（2026-12-16 实跑，ASGI 槽位 K=2000）

```
证明 drain_bound：∀T≥0：1×T ≤ 600  ⟺  T ≤ 600
证明 overhead_budget：∀c≥0：1×(600 + c) ≤ 600  ⟺  c ≤ 0.000
证明 bound_tight：∀c≥0：1×(601 + c) > 600（T 无法再放宽）
证明 read_timeout_covers_queue：∀c∈[0,0.000]：1×(600 + c) ≤ proxy_read_timeout 600s
实测排空 22.0s（批数 1，上游 8s，每请求开销 ≈ 14.000s；实测 T 下 c 预算 592.000s），
模型区间 [8s, 600s] → 在预算内
```

四条都是量词命题，Z3 返回 `unsat`（否命题不可满足）才算证出。
把预算写小（例如允许 c 到 1 秒）会被证伪并打印具体的 c。
