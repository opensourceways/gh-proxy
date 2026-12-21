# 规约（doc/specs.md）

本文件是**五条 spec** 的清单：每条下面列它管哪些性质、每条性质现在有什么判据、还缺什么。

被建模的性质在这里写四段（条件 / 假设 / 界限 / 断言）；单点性质与穷举矩阵的性质
只写在用例上方那一行
`# 性质：<编号> <一句话>`，不在这里展开。模型代码在 `formal/`，入口是
`scripts/formal_check.py`；部署层的集成验收标准见 `tests/integration/ACCEPTANCE.md`。

**编号规则**：`<spec 号>-<两位序号>`，例如 `S1-01`。编号只是标识，没有语义。

`scripts/formal_check.py` 读本文件的 `被建模文件` 与 `blob` 两行做 STALE 比对，
核对本文件的 `## <编号>` 顺序与 `formal/spec.py` 实现的顺序一致，然后按各族的界限枚举；
结论由脚本打印进 CI 日志与 job summary，**不写回本文件**（设计 D4 已定：本文件只放声明式输入）。

**已知缺口**：STALE 只覆盖被建模文件 `app/main.py`。部署容量族读的
`tests/integration/nginx.prod.conf` 与 `scripts/container_check.py` 常量没有 blob——值漂移不会
被发现（`formal/capacity.py` 直接读这些常量，不复制）；真正的风险是**架构漂移**
（例如重写时把 uWSGI 换成 ASGI 服务器，排队公式不再匹配运行时），那要靠人复审。

---

# 五条 spec

| spec | 承诺 | 性质数 | 现在守得住吗 |
|---|---|---|---|
| **S1 代理语义与等价性** | 重写后必须原样保住 | 22 | 部分：4 条有穷举矩阵，其余只有用例；15 条没有改坏行 |
| **S2 白名单、证书校验、凭据不外泄** | 同名 | 9 | 白名单与证书守得住；凭据的响应体 / 响应头 / stderr 有判据，nginx 访问日志没有 |
| **S3 突发容量（2000 并发）** | 2000 个同时到达，300s 内无 502/500/504，600s 内全部完成 | 3 | 容器里成立（闭式解，Z3 对 ∀T、∀c 复核）；生产不成立 |
| **S4 持续 10 QPS** | 持续 10 QPS 不出 502/500/504 | 0 | **守不住**：没有任何性质 |
| **S5 上游占用有上界** | 上游挂住时 worker 不会被永久占住 | 2 | **S5-01 模型被违反**：当前实现没有回源超时（backlog#3376）；S5-02 成立 |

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
| S1-15 | 流按分块大小切片 | 用例 |
| S1-16 | 已消费的流再读抛错，不静默返回空 | 用例 |
| S1-17 | 真实上游不存在的仓库在 `info/refs` 上返回 401 | 在线用例 |
| S1-18 | 真实上游 raw 路径不存在时返回 404 | 在线用例 |
| S1-19 | 真实上游已知 raw 文件原样返回 | 在线用例 |
| S1-20 | 回源请求不补 requests 默认头 | 用例 + 改坏行 |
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
| S3-01 | 队列不拒绝：`min(UWSGI_LISTEN, somaxconn) ≥ N` | 容量模型 + 容器验收 |
| S3-02 | 排队期间不 504：`uwsgi_read_timeout ≥ ceil(N/W) × T` | 容量模型 + 容器验收；余量由 Z3 复核 |
| S3-03 | 全部消化：`批数 × (T + c) ≤ D`，c 为每请求开销 | 容量模型 + 容器验收；**闭式解，Z3 对 ∀T、∀c 复核** |

### 三组配置的证出结果（2026-12-15）

| 配置 | 批数 | 证出的上界 | 开销预算 | 结论 |
|---|---|---|---|---|
| 容器判定用：W=32、`read_timeout` 600s、somaxconn 4096 | 63 | `63×T ≤ 600 ⟺ T ≤ 9` | `c ≤ 0.524`（实测 0.306） | 成立 |
| 生产实测：W=16、`read_timeout` 60s、somaxconn 128 | 125 | `125×T ≤ 60 ⟺ T ≤ 0` | `c ≤ 0.480` | **不成立**：连 T=0 都排不完 |
| 只把 W 换成 16，其余取容器值（`read_timeout` 600s、`somaxconn` 4096、连接数 8192） | 125 | `125×T ≤ 600 ⟺ T ≤ 4` | `c ≤ 0.800` | **不成立**：上游 8 秒时 `125×8 = 1000s` 超过 600s 窗口；上游 4 秒才成立 |

也就是：验收用的「2000 并发、上游 8 秒、600 秒内排完」只在 **32 个 worker** 下成立；
生产常态 16 个 worker 时，上界只有 4 秒。这还没算 nginx 的 `worker_connections 1024`
（2000 个客户端在 nginx 层就放不下）与 `somaxconn 128`（backlog 被截断）。

单组配置可以用 CLI 直接判：

```bash
python scripts/formal_check.py --workers 16 --read-timeout 600 \
    --somaxconn 4096 --listen 2048 --connections 8192 --upstream 8
# → S3 判定：不成立（上游 8s 时 125×8=1000s > 600s）；把 --upstream 换成 4 就成立
```

**缺什么**：模型没算 nginx 的 `worker_connections` / `worker_rlimit_nofile`；
生产 Pod 实测（2026-12-15）`worker_processes 1`、`worker_connections 1024`、`somaxconn 128`——
**2000 并发在生产有四处放不下**（nginx 连接数、listen backlog、worker 数、60s 读超时），
要成立这四处都得改。活性（worker 会不会被永久占住）不在本族，见 S5。

## S4 持续 10 QPS

**没有任何性质。** 缺一条限速 10 QPS 的 spec（持续多久、不许出现什么状态码），
以及对应的容器实测。生产实测平均 5.13 QPS、峰值约 9.5；按 32 worker、p50 0.325s 算容量约 98 QPS，
10 QPS 有余量——缺的是判据，不是容量。

## S5 上游占用有上界

| 编号 | 性质 | 判据 | 现在 |
|---|---|---|---|
| S5-01 | 凡被占用的 worker，最终都会释放（`(r ∈ inFlight) ~> (r ∉ inFlight)`） | TLA+ 模型检测（`formal/tla/GhProxyWorkers.tla`） | **不成立**（当前实现无回源超时） |
| S5-02 | 每个请求最终都有结果：成功 / 代理失败 / 客户端 504 | 同上 | 成立 |

两条分开写是因为真实事故的形态是：**客户端全都拿到 504，worker 却全卡死**。
只写「请求最终有结果」会漏掉事故（nginx 的 60s 会替它满足）；只写「worker 释放」又说不清
客户端到底怎么了。所以模型里同时建了 nginx 60s 那一层（`ClientTimeout` 动作：客户端 504、
worker 不释放）。

模型检测跑两份配置（`scripts/tla_check.py`），每份都有**必须出现**与**不许出现**的判定：

| 配置 | 建模的行为 | 期望 |
|---|---|---|
| `fair.cfg`（有回源超时） | 要实现的代理行为 | S5-01、S5-02 都成立，TLC 报 `No error` |
| `nolimit.cfg`（无回源超时） | **当前 `app/main.py`** | S5-01 必被违反；**S5-02 必须成立** |

第二条的 S5-02 必须成立是重点：如果它也报违反，说明模型又把 504 那层漏了；
如果 S5-01 没被违反，说明模型没在检查释放。两种情况脚本都判红。

**生产已核实（2026-12-15，`gh-proxy` ns 两个副本）**：

- `/etc/uwsgi/uwsgi.ini` 没有 `threads`，环境变量也没有 `UWSGI_THREADS`；
  实际进程 17 个 = 1 master + 16 worker（`UWSGI_CHEAPER_INITIAL=16`，上限 `UWSGI_PROCESSES=32`）
  → **一个 worker 一次只处理一个请求**，模型的核心假设成立；
- 全仓 `grep read_timeout /etc/nginx/` 无命中 → nginx 用默认 **60s**，与模型的 `ClientTimeout` 一致；
- `worker_processes 1`、`worker_connections 1024`（见 S3）。

`S5-01` 的写法有过一次教训：最初写成 `<>(inFlight = {})`，初始状态 `inFlight` 就是空的，
第一步就成立，永远绿——空真。改成「凡占用过 → 最终不再占用」之后才真的会红。

**缺什么**：`app/main.py` 的回源调用没有超时，所以现在这条性质**不成立**。模型已经把
事故形态固定下来（backlog#3376）；要转绿得给回源加超时 / 释放路径，那是代码改动，不在本 PR。

---

# 有界穷举矩阵与被建模的性质

**S1 与 S2-09 不是形式化验证**：它们是把真实 `app/main.py` 起起来、在有限输入上穷举的测试，
放在 `tests/test_passthrough_matrix.py`（5760 + 6 组合）与 `tests/test_unreachable_matrix.py`
（36 组合），跑在 pytest job。只在枚举到的点上给结论。

被形式化方法处理过的只有两处，但分量差很远：

- **S3 的容量上界**：线性算术的**闭式解**（`批数 = ceil(N/W)`，`T 上界 = 窗口 // 批数`）。
  `formal/proof.py` 用 Z3 对 ∀T、∀c 复核这三条式子——**命题是平凡的**，价值在「公式与配置一致」，
  不在证明难度。一个除法不该被包装成这套设计的卖点。
- **S5 的活性**（TLA+ 模型检测）：无限多种交错顺序里找环，枚举与闭式解都给不出结论，
  这才是真正需要形式化方法的地方。
下面 S1/S2 的四段保留为矩阵的规格说明，标题是 `###`——不会被当成被建模的性质。
S1 与 S2-09 是**直接打在真实 `app/main.py` 上的有界穷举**（`formal/runtime.py` 起真实服务），
不是抽象模型；只有部署容量族是解析模型（排队算术）。

## 透传族共用设定（S1-01 … S1-04）

- 模型：`formal/passthrough.py`
- 被建模文件：`app/main.py`
- blob：`a2bc092ed542c95612ca92dc165cebd98159c79b`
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
  - 部署层（nginx/uWSGI）的队列与缓冲不在本族，由 S3 与 `tests/integration/ACCEPTANCE.md` 看护。
- 时限：单次枚举 120 秒（`--deadline` 可改）。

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

- 模型：`formal/unreachable.py`（异常用真实 `requests` 打本地不可达 / 静默端点取得，
  类型与文本都不造假）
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
2. 客户端带来的凭据（token 值、Basic 的 base64 串、userinfo）不出现在响应 body、任何响应头、stderr、
   stdout 访问日志里。body 保留可读信息（异常类型 + 脱敏后的文本），但脱敏是事后擦除——规则漏一种就漏一种，
   `tests/test_proxy.py::test_error_detail_redacts_every_credential_shape` 逐形态钉住已知形状；
   访问日志的 `error_detail` 走同一套 `_redact`（`tests/test_observability.py::test_error_detail_in_log_is_redacted`），
   矩阵用例同时抓取 stdout 验证。

---

# 可观测性族（S6-01 … S6-03）

访问日志（O2/O3）是新增的行为面：每个请求恰好一行结构化 JSON 写到 stdout，字段里的 request id、
outcome、阶段耗时是排查与告警的输入。这一族把三句最容易在重构中静默丢失的话钉住；它们是入口层
行为，用自起服务 + 替身上游验证，不走形式化模型。

- 模型：无
- 界限：{200 流式, 403 invalid_input, HEAD, 204, 304, 首块前断连, 中途断连, 上游失败} × {rid 合法, 非法, 缺失}
- 假设：stdout 的一行 = `_write_access_log` 的一次调用；日志写失败不影响响应

### S6-01 合法的 X-Request-Id 原样透传并回显，非法或缺失则换成新 id

### 条件

客户端请求带或不带 `X-Request-Id`。

### 假设

合法性由 `REQUEST_ID_RE` 定义（长度 ≤ 64 的可见 ASCII，不含空白与控制字符）。

### 界限

rid ∈ {合法, 非法（含空白/非 ASCII）, 缺失}。

### 断言

1. 合法 rid：转发给上游的 `X-Request-Id` 与响应头 `X-Request-Id` 都等于客户端传来的值；
2. 非法或缺失：上游收到的与响应头回显的是同一个新 id，且不等于客户端传来的非法值。

机检：`tests/test_observability.py::test_request_id_is_forwarded_and_echoed`、
`::test_invalid_request_id_is_replaced`；改坏行见 `tests/mutation_registry.py`。

### S6-02 每个请求恰好写一行访问日志

### 条件

任意代理请求，含 HEAD、204、304、流式提前断连、上游失败。

### 假设

stdout 的一行 = `_write_access_log` 的一次调用。

### 界限

界限见族首。

### 断言

对界限内每个请求，stdout 恰好新增一行 JSON，含 `rid`、`path`、`status`、`outcome`、`duration_ms`。

机检：`tests/test_observability.py`（`# 性质：S6-02` 的 11 个用例）；改坏行见 `tests/mutation_registry.py`。

### S6-03 失败按阶段分类，http 上游不误标为 tls

### 条件

上游调用或响应体读取抛出异常。

### 假设

阶段由 O3 握手打点推断（`_TimedSSLContext.wrap_socket` 的起止时间戳：未进入握手为 connect，进入未完成为 tls，完成为 header）；
没有时间戳可用（http 上游、经 HTTP(S)_PROXY、计时钩子自检失效）时记 `unknown`，不猜。
errno 取异常链上第一个带 errno 的 OSError。

### 界限

失败 ∈ {DNS 失败, 连接被拒, 握手失败, 响应头前断开, 非法响应头（Content-Length）, 响应体中断, http 上游失败, 第二跳失败}。

### 断言

1. `error_stage` ∈ {dns, connect, tls, header, body, unknown}，`outcome` = `_UPSTREAM_OUTCOME[error_stage]`；
2. 没有 TLS 阶段记录时，失败不标为 `tls`；
3. 第二跳的失败不复用第一跳记录的阶段。

机检：`tests/test_observability.py`（`# 性质：S6-03` 的用例）；改坏行见 `tests/mutation_registry.py`。

---

# 部署容量族（S3-01 … S3-03）

容器测试（`tests/integration/ACCEPTANCE.md`）验的是**一点**（T=8s、容器 profile）。这一族把那份
spec 变成**配置上的可判定断言**，并枚举上游耗时给出容量边界——毫秒级，不需要 9 分钟的容器跑。

- 模型：`formal/capacity.py`（排队算术，不是仿真）
- **W 的口径**：模型取 `UWSGI_PROCESSES=32`，这是**上限**；生产常态只有 16 个 worker
  （`UWSGI_CHEAPER_INITIAL=16`，2026-12-15 实测 17 个 uwsgi 进程 = 1 master + 16 worker）。
  也就是说模型对「并发处理能力」偏乐观一倍；突发时 uWSGI 会 spawn 到 32，但启动过程不在模型里。
- 参数来源（不写死）：`scripts/container_check.py` 的 `PROD_ENV` / `BURST` / `ORIGIN_DELAY` /
  `CONSUME_WINDOW`，`tests/integration/nginx.prod.conf` 的 `uwsgi_read_timeout`
- `somaxconn` 钉成两个 profile，**不读宿主机 `/proc`**（CI 结论不能因为 runner 镜像换默认
  sysctl 而变红变绿）：容器 profile = 4096（判定用），生产 profile = 128（只打印）；
  环境变量 `SOMAXCONN` 可覆盖容器 profile 做临时评估
- 假设：worker 全被占满时按批处理，每批 W 个请求同时进行，批数 = `ceil(N/W)`；
  忽略 worker 扩缩容的过渡时间与响应体传输时间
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

N 取配置值（2000），somaxconn 取容器 profile。

### 断言

`min(UWSGI_LISTEN, somaxconn) ≥ N`。内核会按 `somaxconn` 静默截断 backlog，
截断后队列满 → nginx `connect()` EAGAIN → 502。

## S3-02 排队期间不 504

### 条件

请求在 accept 队列里等待 worker。

### 假设

见部署容量族共用设定。

### 界限

T ∈ {1, …, 30} 秒。

### 断言

`uwsgi_read_timeout ≥ ceil(N/W) × T`（最大排队等待）。

## S3-03 全部消化

### 条件

同 S3-02。

### 假设

见部署容量族共用设定。

### 界限

T ∈ {1, …, 30} 秒。

### 断言

`批数 × (T + c) ≤ D`，其中 c 是每请求的代理开销（建连、转发、nginx 一圈）。

`c` **不是常数**，它随响应大小与客户端读速变化，所以模型把它当成一个只知上界的量，
和 T 一起做全量量化。可宣布的结论是：

> 只要每请求开销 `c ≤ 11/21 ≈ 0.524` 秒，上游耗时 9 秒仍能在 600 秒内排空；
> 而上游 10 秒时，无论 c 多小都排不完。

复核（Z3，`formal/proof.py`）：三条量词命题，`unsat` 才算复核通过，`unknown` 按无结论处理
（退出 3）。实测每请求开销 ≈ 0.306s（523.3s / 63 批 − 8s），在 0.524s 预算内。

---

# 结论三态与退出码

| 结论 | 含义 | 退出码 |
|---|---|---|
| violation | 界限内存在使某条性质为假的组合，打印反例 | 1 |
| stale | `app/main.py` 的 blob 与本文件记录的不一致（穷举矩阵的规格也会受影响） | 2 |
| 界限内通过 | 部署容量三条在容器 profile 上成立，且 Z3 的三条定理全部 `unsat`（证出）；穷举矩阵在 pytest job 里另外判定 | 0 |
| 无结论 | Z3 返回 `unknown`（没证出来） | 3（拦合并） |
| config-error | 本文件缺 `被建模文件` / `blob`，或性质编号与模型实现不一致 | 4 |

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

# 附录：S3 的 Z3 复核输出（2026-12-15 实跑）

```
证明 overhead_budget：∀c≥0：63×(9 + c) ≤ 600  ⟺  c ≤ 0.524
证明 over_budget_T：∀c≥0：63×(10 + c) > 600（T 无法再放宽）
证明 read_timeout_covers_queue：∀c∈[0,0.524]：63×(9 + c) ≤ uwsgi_read_timeout 600s
实测每请求开销 ≈ 0.306s（523.3s / 63 批 − 上游 8s），预算 0.524s → 在预算内
```

三条都是量词命题，Z3 返回 `unsat`（否命题不可满足）才算证出。
把预算写小（例如允许 c 到 1 秒）会被证伪并打印具体的 c。
