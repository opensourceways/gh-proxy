# gh-proxy 异步化（ASGI）设计：回源超时 + 显式并发上限

> 本文只做设计，不改运行代码。实现拆成后续 PR，见 §10。
> 事实来源：本文所有「现状」条目都能落到 `app/main.py`（master `8f78403`）的具体行、
> `ascend-ci-deployment/manifests/gh-proxy/` 的具体文件，或 [backlog#3376](https://github.com/opensourceways/backlog/issues/3376) 的事故复盘。
> 推论与待验证项分别标注「推论」「待实测」，不要当成已验证结论。

## 0. 结论先行

1. **异步化解决的是「一个慢请求占住一个 worker」这个结构性约束**，它让
   「worker 全被占满 → accept 队列溢出 → 毫秒级 502」这条链在结构上不再成立。
2. **异步化不解决「上游不回数据」**。没有超时的 ASGI 只是把「N 个 worker 被钉死」
   换成「无上限的挂起协程」，失败形态从 504/502 变成 fd / 内存耗尽，更难发现。
   所以 **超时是异步化的前提，不是它的副产品**。
3. 因此落地顺序是：**先在现有同步代码里加超时（改动小、可独立验证）→ 再评估是否需要 ASGI**。
   若只为解决 11/03 那次事故，第 1 步就够了；ASGI 的收益在于把并发上限从
   「`UWSGI_PROCESSES`」变成「自己定的数」，以及让慢客户端不再占用任何执行槽位。
4. 本文给出 ASGI 方案的目标、约束、连带改动与验收用例，供评审判断是否值得做。

## 1. 现状（可核对）

| 事实 | 位置 |
| --- | --- |
| 回源调用没有 timeout | `app/main.py:171` `requests.request(..., stream=True, allow_redirects=allow_redirects)` |
| 响应体是同步生成器 | `app/main.py:67-107` 自定义 `iter_content`；`app/main.py:178` 逐块产出 |
| 以同步流式响应返回 | `app/main.py:188` `Response(generate(), headers=headers, status=r.status_code)` |
| size limit 只看 `Content-Length` | `app/main.py:174`；`size_limit` 默认 999GB（`app/main.py:18`），等于关闭 |
| import 期就发起网络请求 | `app/main.py:44-45` 拉首页与 favicon（带 `timeout=10`） |
| uWSGI 只配了 module / callable | `app/uwsgi.ini`；`listen` 未设 → uWSGI 默认 100 |
| 依赖未锁版本 | `Dockerfile` `RUN pip install flask requests` |
| 默认底座是 python3.7 | `Dockerfile` `ARG BASE_IMAGE=guysoft/uwsgi-nginx:python3.7`；CI 构建用 `tiangolo/uwsgi-nginx-flask:python3.12` |
| 底座用 supervisord 拉起 nginx + uWSGI | `Dockerfile` `CMD ["/start.sh"]` |
| Pod 内 nginx → uWSGI 走 unix socket | `ascend-ci-deployment/manifests/gh-proxy/nginx.conf`：`uwsgi_pass unix:///tmp/uwsgi.sock`、`uwsgi_buffer_size 64k`、`uwsgi_buffers 8 64k`、`uwsgi_busy_buffers_size 128k` |
| Pod 内 nginx 读超时是默认 60s | 同上，`uwsgi_read_timeout` 未显式配置（PR [#3182](https://github.com/opensourceways/ascend-ci-deployment/pull/3182) 只是把它写显，行为不变） |
| ingress 层读超时 3600s、请求体上限 10m | `ascend-ci-deployment/manifests/gh-proxy/server-ingress.yaml` 注解 |
| uWSGI stats 靠 sidecar 采集 | `server-deployment.yaml`：`UWSGI_STATS=127.0.0.1:1717` + `uwsgi-stats-log` 每 10s 打一行 JSON |

链路里有**两层 nginx**：ingress-nginx（读超时 3600s）与 Pod 内 nginx（读超时 60s）。
11/03 的 504 来自后者，`request_time=60.001~60.003s` 可以佐证。

## 2. 问题分解：三种「占用」必须分开处理

复盘里「worker 被钉住」其实是三种不同状态，释放条件与对策都不同：

| 占用类型 | 现状释放条件 | 异步化之后 | 对策 |
| --- | --- | --- | --- |
| A. 等上游首字节（连接活着但不回数据） | **无上界**。只有上游返回 / RST / 进程死才释放；TCP 重传超时不会触发（没有未确认报文） | 协程挂起，不占 worker，但**仍然无上界** | 连接/读超时 + 速率下限（§3.1） |
| B. 涓流（每 60s 内有字节，但极慢） | 无上界。`uwsgi_read_timeout` 是「两次读之间」的超时，有字节就不触发 | 同 A | **速率下限 + 持续时长**，不能只靠 read timeout |
| C. 写下游被反压（缓冲/临时文件满、客户端慢） | nginx 60s 断开后 worker 下次写拿到 EPIPE 释放；另有 uWSGI `socket-timeout`（默认值与镜像是否覆盖**待实测**） | 协程挂起，不占 worker | 保持 nginx 缓冲；不要把 `uwsgi_max_temp_file_size` 调小（调小会提前退化成同步透传，反而把 A/B 的问题引到 C） |

推论：11/03 事故窗口内 `Respawned uWSGI worker` 为 0、恢复瞬间 84 + 108 条一起完成，
更符合 A/B 而不是 C。但 backlog#3376 自己写明「未证实每个 worker 堵在 DNS / TCP / TLS / 等首字节哪一段」，
**本设计不依赖这个判断**——三种类型都要有界。

## 3. 设计目标（可验证）

| 编号 | 目标 | 验收方式 |
| --- | --- | --- |
| G1 | 上游无响应时，请求在有界时间内以明确状态码结束，且上游连接被关闭 | §9 T2 |
| G2 | 客户端断开时，上游请求被取消，不继续下载 | §9 T3 |
| G3 | 并发超过上限时快速失败，不堆叠到 60s | §9 T1 |
| G4 | 代理语义不变 | §9 T6（[gh-proxy#1](https://github.com/opensourceways/gh-proxy/pull/1) 的 C1–C6 离线用例全绿） |
| G5 | 内存与 fd 有界，不随响应体大小增长 | §9 T5 |
| G6 | 大响应头不回归成吞状态码的 502 | §9 T7（[#2478](https://github.com/opensourceways/ascend-ci-deployment/issues/2478) 的守卫） |

## 4. 方案

### 4.1 三层超时（缺一不可）

| 层 | 作用 | 说明 |
| --- | --- | --- |
| 连接超时 | 建连（含 TLS） | 直接用客户端库的 `connect` |
| 读超时 | 两次读之间的最大间隔 | **不能单独依赖**：涓流场景（类型 B）永远不触发 |
| 速率下限 / 总时长上限 | 低于 X 字节/秒持续 Y 秒即中断；或整个响应超过 T 秒 | 见下方「不要用单一总时长」 |

**不要用单一总时长上限**：11/03 恢复瞬间那条 200 响应是 866,758,228 字节，
合法的大 pack 传输可以跑很久，一刀切的总时长会误杀正常 clone。
本组织已有可用先例：git-cdn 用 git 的 `http.lowSpeedLimit` / `http.lowSpeedTime`
把「百 KB/s 且不断连」的上游流自杀掉（见 `ascend-ci-deployment/manifests/git-cdn/chart/values.yaml`
「回源限速保护」注释，实测 triton 一次回源 3826s、均速 138KB/s）。
**建议沿用同一口径**：速率下限 + 持续时长，而不是总时长。

无论哪种，异常路径必须在 `finally` 里关闭上游流，否则超时只是「不再读」，连接仍占着。

### 4.2 显式并发上限

- 入口处用信号量/连接池上限控制**同时在途**的代理请求数；拿不到槽位立即返回 503（带 `Retry-After`），
  不排队等 60s。这一条同时是 backlog#3376 的建议 3。
- 上限 N 怎么定（推论，需压测确定）：
  `N = min(内存上界 / 单请求缓冲, 出口带宽可支撑的并发, 上游可接受的连接数)`。
  单请求缓冲按 chunk 大小 + socket 缓冲估；`requests` 现在用 `CHUNK_SIZE = 10KB`（`app/main.py:43`），
  异步实现要显式定这个值并纳入内存预算。
- nginx 侧 `limit_conn` 作为第二道闸，防止绕过应用层的连接堆积。

### 4.3 客户端断开 → 取消上游

这是同步模型做不到的：nginx 的 60s 只关 nginx↔uWSGI 这条连接，
**不会取消应用对 GitHub 的调用**（`app/main.py:171` 没有 timeout，uWSGI 没开 harakiri）。

异步模型下应当能取消，但**是否在「等待上游」期间就能感知断开，取决于 ASGI 服务器的实现**
（服务器通常在 `send` 失败或收到 `http.disconnect` 时才取消任务）。
因此：

- 实现上要么显式监听 `http.disconnect` 并取消上游任务，要么在首次 `send` 失败时关闭上游流；
- **必须用 §9 T3 实测确认，不能假设**。若实测发现等待上游期间感知不到断开，
  则 G2 只能退化为「超时后释放」，需要在文档里如实写明。

### 4.4 流式转发，不缓冲整个响应

- 上游用流式接口逐块读，响应体用异步生成器逐块吐给 ASGI 服务器；**禁止**把整个 body 读进内存。
- 请求体沿用现状语义（`request.data` 整体读入），ingress 侧 `proxy-body-size: 10m` 是当前上限；
  异步化时确认这个上限是否仍合适。
- `size_limit`（`app/main.py:174`）只对带 `Content-Length` 的响应生效，
  `git-upload-pack` 这类 chunked 响应不会触发。**不要把它当成大包隔离手段。**

### 4.5 框架选择（三个选项，按改动面排序）

| 选项 | 做法 | 改动面 | nginx 是否要改 | 现有测试 | 风险 |
| --- | --- | --- | --- | --- | --- |
| A. 不上 ASGI，uWSGI + gevent | 协程化 socket，保留 Flask / `uwsgi_pass` | 最小（改启动参数 + monkey-patch） | 否 | 基本可用 | monkey-patch 与 [gh-proxy#6](https://github.com/opensourceways/gh-proxy/pull/6) 的 phases 钩子是否兼容**待实测** |
| B. Flask → Quart | ASGI，API 接近 Flask | 中（视图与响应构造） | 是（`uwsgi_pass` → `proxy_pass`） | 需改为异步测试客户端 | 语义差异需逐条核对 |
| C. Starlette/FastAPI + 异步 HTTP 客户端 | 全新实现 | 大 | 是 | 需重写 | 回归面最大，但控制最清晰 |

建议：**A 作为「不上 ASGI 的中间档」先评估**；若确定要 ASGI，选 B 还是 C 由实现者按
「能否保持 C1–C6 语义」决定，本文不预设。

### 4.6 连带改动（在另一个仓库，另开 PR）

`ascend-ci-deployment/manifests/gh-proxy/` 必须同步改，否则新应用跑不起来或回归：

| 项 | 现状 | 异步化后 |
| --- | --- | --- |
| Pod 内 nginx 反代 | `uwsgi_pass unix:///tmp/uwsgi.sock` | `proxy_pass http://127.0.0.1:<port>` |
| 大响应头缓冲 | `uwsgi_buffer_size 64k` / `uwsgi_buffers 8 64k` / `uwsgi_busy_buffers_size 128k` | 换成 `proxy_buffer_size` / `proxy_buffers` / `proxy_busy_buffers_size`，**64k 必须一起搬过去**，否则 [#2478](https://github.com/opensourceways/ascend-ci-deployment/issues/2478) 的大响应头 502 会回归 |
| 超时指令 | `uwsgi_connect_timeout` / `uwsgi_read_timeout` | `proxy_connect_timeout` / `proxy_read_timeout` |
| worker 数 | `UWSGI_PROCESSES` / `UWSGI_CHEAPER` / `UWSGI_CHEAPER_INITIAL` | 换成 ASGI 服务器的并发参数 + 应用层信号量 |
| 可观测 | `UWSGI_STATS=127.0.0.1:1717` + `uwsgi-stats-log` sidecar | **失效**，需换成应用侧指标或结构化日志（[gh-proxy#6](https://github.com/opensourceways/gh-proxy/pull/6) / [backlog#3351](https://github.com/opensourceways/backlog/issues/3351) 方向） |
| 底座 | 默认 `python3.7` | 异步 HTTP 客户端与 ASGI 服务器的新版本不支持 3.7（**具体下限以锁定版本为准，实现 PR 里确认**）；CI 已在用 python3.12，默认底座要一起切 |
| 依赖 | `pip install flask requests` 未锁版本 | 必须锁版本，并复跑 phases 相关测试 |

## 5. 明确不做

- **不靠 `size_limit` 302 做大包隔离**：chunked 响应没有 `Content-Length`，判断不成立（`app/main.py:174`）。
- **不把大包 302 回 github.com 让客户端直连**：直连路径在本组织已被证明不可靠
  （[#3179](https://github.com/opensourceways/ascend-ci-deployment/pull/3179) 记录 wlcb-002 直连大仓库 `info/refs` 偶发 245~550s）。
- **不靠调大 `uwsgi_buffers` / `uwsgi_max_temp_file_size` 解决问题**：那是缓冲上限，不是占用上界；
  调小反而提前退化成同步透传。
- **不引入自动重试**：上游已经挂起时重试只会放大压力。
- **不在本文里改任何运行代码。**

## 6. 灰度与回滚

- hk-001 的实例（`gh-proxy.osinfra.cn`）当前**不承接 CI 流量**：所有集群的 squid
  `urlRewrite.ghProxyHost`（`argocd/clusters/squid-rpardini/values-*.yaml`，14 个文件）
  都指向 `gh-proxy.test.osinfra.cn`；用 gh-proxy 的 git-cdn 实例（chart 默认值，
  以及 wlcb-002 / suzhou 的覆盖）同样指向它，hk-001 自己的 git-cdn 则是直连 github.com。
  打 `gh-proxy.osinfra.cn` 的只有 gh-proxy-probe 观测点。它是天然的灰度位。
- 顺序：新镜像 → hk-001 部署 → §9 用例 → 压测定 N → 再单独评估是否切 DNS。
- 回滚：镜像 tag 回退 + `manifests/gh-proxy` revert。

## 7. 需要评审拍板的问题

1. 只做「同步代码加超时」是否已经足够？ASGI 的额外收益（并发上限可调、慢客户端不占槽位）是否值得这次重构？
2. 并发上限 N 的初值与压测方法。
3. 速率下限的阈值（字节/秒 × 持续秒数）取多少，是否与 git-cdn 的 `http.lowSpeed*` 保持一致。
4. 客户端断开取消上游（G2）如果实测做不到，是否接受退化为「仅超时释放」。
5. 可观测性替换方案（uWSGI stats 失效后，用什么保证 502/504 仍然可发现）。

## 8. 风险

| 风险 | 说明 |
| --- | --- |
| 断开检测依赖服务器实现 | 见 §4.3，G2 可能达不到 |
| 并发上限设错 | 变成新的 503 来源，比 502 更「显式」但同样影响 CI |
| 底座与依赖升级 | python3.7 → 3.12、依赖锁版本；[gh-proxy#6](https://github.com/opensourceways/gh-proxy/pull/6) 的 phases 钩子耦合 `requests` / `urllib3` 内部结构（`Dockerfile` 注释已写明），换客户端后必须重做并复跑 `tests/test_observability.py` |
| 可观测性短期下降 | uWSGI stats 没了，新指标未就绪前，502/504 的发现能力会退步 |
| 语义回归 | Location 改写、白/黑/pass、jsDelivr 跳转等逻辑（[gh-proxy#1](https://github.com/opensourceways/gh-proxy/pull/1) 的 C1–C6）必须逐条保住 |

## 9. 验收用例

| 编号 | 做法 | 期望 |
| --- | --- | --- |
| T1 | 注入慢上游，并发 > N | 超出部分**快速** 503；无 60s 堆叠；无请求无限挂住 |
| T2 | 上游完全静默 | 有界时间内结束；`ss` 观测到上游连接被关闭 |
| T3 | 客户端中途 abort | 上游连接关闭 / 任务取消；若做不到，如实记录并降级 G2 |
| T4 | 上游每 30s 吐 1 字节 | 速率下限生效（read timeout 不会触发，必须靠这一条） |
| T5 | 826MB 级响应 | 进程内存不随 body 线性增长 |
| T6 | [gh-proxy#1](https://github.com/opensourceways/gh-proxy/pull/1) 的 C1–C6 离线用例 | 全绿（代理语义不变） |
| T7 | 上游回 4.6KB 响应头 | 不出现吞掉真实状态码的 502（[#2478](https://github.com/opensourceways/ascend-ci-deployment/issues/2478) 回归守卫） |

现有可复用的在线用例：[gh-proxy#1](https://github.com/opensourceways/gh-proxy/pull/1) 的
`tests/integration/test_queue_limit.py`（并发超过 worker 数不挂死、突发后恢复）。
异步化后「worker 数」变成「并发上限 N」，该用例的参数要跟着改。

## 10. 关联

- 事故复盘：[backlog#3376](https://github.com/opensourceways/backlog/issues/3376)
- 应用侧可观测性：[backlog#3351](https://github.com/opensourceways/backlog/issues/3351)、[gh-proxy#6](https://github.com/opensourceways/gh-proxy/pull/6)（**均未合入**，本文不假设其已落地）
- 场景模型与测试骨架：[gh-proxy#1](https://github.com/opensourceways/gh-proxy/pull/1)（C7 并发与 worker 饱和）
- 部署侧：[ascend-ci-deployment#2463](https://github.com/opensourceways/ascend-ci-deployment/issues/2463)（单副本排队）、[#2478](https://github.com/opensourceways/ascend-ci-deployment/issues/2478)（大响应头 502）、[#2476](https://github.com/opensourceways/ascend-ci-deployment/issues/2476)（hk-001 承载位）、[#3182](https://github.com/opensourceways/ascend-ci-deployment/pull/3182)（容量恢复）

## 11. 落地进度

| 步骤 | 状态 | 位置 |
|---|---|---|
| 1. 回源超时 + 关流 | 已实现（ASGI 版；连接 30s / 读 300s，`GH_PROXY_CONNECT_TIMEOUT` / `GH_PROXY_READ_TIMEOUT`） | `app/asgi.py` |
| 2. 显式并发上限（超限 503） | 已实现（K 默认 2000；`GH_PROXY_MAX_INFLIGHT`） | `app/asgi.py` |
| 3. 客户端断开 → 取消上游 | 已实现（流式生成器 finally 关上游并归还槽位） | `app/asgi.py` |
| 4. §4.1 速率下限 / 总时长上限 | 已实现：低速默认 1MiB/s 持续 60s（`GH_PROXY_LOW_SPEED_LIMIT` / `GH_PROXY_LOW_SPEED_TIME`）；总时长上限默认关闭（`GH_PROXY_MAX_DURATION=0`，设计不建议单一总时长） | `app/asgi.py` |
| 仓库容器链路切换 | 已实现：nginx `proxy_pass` → uvicorn（`start.sh` / `Dockerfile` / `entrypoint.sh`） | 本仓库 |
| 容器级验收 T4/T5 | 已实现：C5（826MB 响应 RSS/fd）与 C6（涓流 60s 被中断） | `scripts/container_check.py`、`tests/integration/` |
| 形式化模型 | `GhProxyAsync.tla` 加涓流/低速；`GhProxyStreaming.tla` 加 G5（内存/fd 有界） | `formal/tla/`、`scripts/tla_check.py` |
| 部署侧 | 未做：`ascend-ci-deployment` 的 nginx.conf 与 server-deployment 仍是 `uwsgi_pass` / `UWSGI_*` | 另一仓库 |

### 11.1 ASGI 实现（方案 C：Starlette + httpx）

`app/asgi.py`：

- 语义复用 `app.main` 的纯函数与配置（`check_url`、`exp1..exp5`、三张名单、`jsdelivr`、
  `size_limit`、`_redact`），不复制判定逻辑；
- 连接/读超时用 `httpx.Timeout`；并发上限用非阻塞计数（`_Cap`），超限 503 + `Retry-After`；
- 流式转发 `aiter_raw()`，生成器的 `finally` 关上游并归还槽位——客户端断开时生成器被取消，
  也会走到这里，这就是 §4.3 的取消；
- 低速检测按窗口算：每 `LOW_SPEED_TIME` 秒结算一次窗口吞吐，低于 `LOW_SPEED_LIMIT` 就中断
  （读超时抓不到涓流）；总时长上限默认关闭；
- `tests/test_asgi.py` 16 条用例 + `tests/test_asgi_matrix.py` 5 条矩阵用例覆盖同一批行为。

**部署侧仍是旧拓扑**：本仓库已切到 ASGI，但 `ascend-ci-deployment` 的 nginx.conf 与
server-deployment 还没改成 `proxy_pass` / uvicorn；生产实际运行仍是 Flask + uWSGI，直到那边切换。
