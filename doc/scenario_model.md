# gh-proxy 场景模型（能力 → 场景 → 判定）

本文件定义 gh-proxy 被测的三层结构：

| 层 | 内容 | 位置 |
|---|---|---|
| L1 能力（`C*`） | 服务对外承诺的行为 | 本文 |
| L2 场景（`S<cap>.<n>`） | 能力在具体输入/时序下的分支 | 本文 |
| L3 用例 | 一条场景对应的 pytest 用例 | [test_case_design.md](./test_case_design.md) |

规则：每个 `S` 至少有一条用例；新增用例必须先落到某个 `S`，否则说明能力模型缺了一层。
判定规则见 [meta_test.md](./meta_test.md)。

## C1 URL 识别：只代理 GitHub 的 5 类路径

**能力** 只有 release/archive、blob/raw、info/git-*、raw.githubusercontent、gist 五类 URL
进入代理；其余一律 403，不做任何转发。这是防止被当成开放代理的第一道闸。

| 场景 | Given | When | Then |
|---|---|---|---|
| S1.1 合法五类 | URL 命中 exp1–exp5 | `check_url()` | 返回 match，`author`/`repo` 解析正确 |
| S1.2 非 GitHub / 路径不全 | 任意站外域、缺 repo、纯 host | `check_url()` | 返回 `False`；handler 返回 403 `Invalid input.` |

## C2 访问控制：白名单 → 黑名单 → pass 的顺序

**能力** 先白后黑，白名单不匹配直接 403；`pass` 命中时只做 302，不消耗代理带宽。

| 场景 | Given | When | Then |
|---|---|---|---|
| S2.1 黑名单精确/通配 | `black_list` 含 `author/repo` 或 `*/repo` | 请求该仓库 | 403 `Forbidden by black list.` |
| S2.2 白名单未命中 | `white_list` 不含该仓库 | 请求 | 403 `Forbidden by white list.` |
| S2.3 pass 命中 | `pass_list` 含该仓库 | 请求 archive | 302 回原 URL，带原 query |

## C3 代理语义：透传不改写

**能力** 状态码、响应头、body 原样透传；查询串保留；入站 `Host` 必须剥离，
否则上游按 gh-proxy 的域名路由会 404。

| 场景 | Given | When | Then |
|---|---|---|---|
| S3.1 透传 | 上游 206 + 自定义头 | 经代理 GET | 客户端拿到 206、原头、原 body |
| S3.2 查询串 | 请求带 `?token=` | 经代理 | 上游 URL 保留 query |
| S3.3 Host 剥离 | 请求头带 `Host: gh-proxy...` | 经代理 | 转发头里没有 `Host` |

## C4 重定向策略

**能力** jsDelivr 与 size limit 只允许 302，不代理大文件；上游 Location 指回 GitHub 时
改写成相对代理路径，指到站外时跟随一次。

| 场景 | Given | When | Then |
|---|---|---|---|
| S4.1 blob 走 jsDelivr | `jsdelivr=1`，blob URL | 请求 | 302 到 `cdn.jsdelivr.net/gh/<author>/<repo>@<ref>/...` |
| S4.2 raw 走 jsDelivr | `jsdelivr=1`，raw.githubusercontent URL | 请求 | 302 到 jsDelivr，保留 `@ref` |
| S4.3 超过 size limit | `Content-Length > size_limit` | 代理 | 302 回原 URL |
| S4.4 站内 Location | 上游 302 指回 github.com | 代理 | `Location` 改成 `/<原 URL>` |
| S4.5 站外 Location | 上游 302 指到 example.com | 代理 | 跟随一次，返回最终 body |

## C5 失败兜底

**能力** 上游异常不能把栈抛给客户端；流已消费的响应不能被二次读取。

| 场景 | Given | When | Then |
|---|---|---|---|
| S5.1 上游抛异常 | `requests.request` 抛 `RuntimeError` | 请求 | 500，body `server error <原因>` |
| S5.2 流已消费 | `_content_consumed=True` 且 `_content` 为 bool | `iter_content()` | 抛 `StreamConsumedError` |

## C6 首页与静态资源

**能力** 首页不参与代理判定，`?q=` 直接跳到对应路径；favicon 由服务端返回。

| 场景 | Given | When | Then |
|---|---|---|---|
| S6.1 首页 | 无参数 | GET `/` | 200，返回 ASSET_URL 首页内容 |
| S6.2 q 跳转 | `?q=<url>` | GET `/?q=...` | 302 到 `/<url>` |
| S6.3 favicon | — | GET `/favicon.ico` | 200，`image/vnd.microsoft.icon` |


## C7 并发与 worker 饱和

**能力** 并发超过 `UWSGI_PROCESSES`（当前 4）时，请求可以排队、可以被 504/502 拒绝，
但不能无限挂住；突发结束后必须自行恢复。

| 场景 | Given | When | Then |
|---|---|---|---|
| S7.1 并发超过 worker 数 | `UWSGI_PROCESSES=4` | workers+2 个并发慢请求 | 每个请求在预算内结束，状态 ∈ {200, 504, 502} |
| S7.2 突发后恢复 | 上一轮突发已结束 | 再发一个正常请求 | 200，30s 内返回 |

判定只锁“有结果、不挂死、能恢复”，不锁“必须几个 200”——那取决于 worker 释放速度与上游带宽。

注意缓冲上限：nginx 默认 `uwsgi_buffering on`、`uwsgi_max_temp_file_size 1024m`，
响应 ≤1GB 时 worker 把数据交给 nginx 就能回池；超过 1GB 会退化成同步转发，
慢客户端重新钉住 worker。这条属部署层，单测测不到。

## C8 安全：不放大调用方权限，不降级上游校验

**能力** 代理只做 GitHub 的受控转发：不替调用方去抓任意地址，不把关掉上游证书校验当排障手段，
也不把客户端带来的凭据写进响应体与日志。

| 场景 | Given | When | Then |
|---|---|---|---|
| S8.1 上游证书校验 | 任意代理请求 | 回源调用 | 不传 `verify=False`，证书校验保持开启 |
| S8.2 凭据不外泄 | 客户端带 `Authorization`，或 URL 里带 userinfo / query token | 代理失败或写访问日志 | 响应体与日志字段里都没有凭据（未修） |

## C9 性能：占用有上界，超限快速失败

**能力** 单个请求对执行槽位与上游连接的占用必须有上界；超过上限时快速失败，
不排队、不堆叠到 nginx 的 60s 读超时。

| 场景 | Given | When | Then |
|---|---|---|---|
| S9.1 上游不回首字节 | 连接建立但上游不回数据 | 代理请求 | 有界时间内结束并释放上游连接（未修） |
| S9.2 涓流 | 上游每 30s 吐 1 字节 | 代理请求 | 速率下限触发，结束并释放（未修） |
| S9.3 并发超限 | 在途请求数已达上限 | 再来一个请求 | 立即 503，不排队（未修） |
| S9.4 客户端断开 | 客户端中途 abort | 代理请求 | 上游请求被取消或关闭（未修） |
| S9.5 连接复用 | 连续多个代理请求 | 回源 | 复用连接池，不每次重新握手（未修） |
| S9.6 响应体流式 | 真实上游的大资产 | 代理请求 | 首字节时间远小于总耗时，不整体缓冲 |

## 尚未覆盖的能力

| 缺口 | 原因 |
|---|---|
| 真实上游链路（GitHub、release 大文件、私有仓库 token） | 需要外网与凭证，属于在线用例，不在单测范围 |
| uWSGI / nginx 层的超时与 buffer | 属部署层（`ascend-ci-deployment/manifests/gh-proxy`），单测不覆盖；`//` 折叠后的**应用侧补偿**已由 S1 之外的 INT-15 离线锁住 |
| 响应 >1GB 时 nginx 停止缓冲、退化为同步 | `uwsgi_max_temp_file_size` 默认 1024m；需真实大文件验证，属部署层 |
| `index.js`（Cloudflare Worker 版本） | 与 Python 版本是两套实现，本仓库的单测只覆盖 `app/main.py` |
