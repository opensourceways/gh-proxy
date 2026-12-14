# 意图（INT）：gh-proxy 要保证的行为，以及为什么

一条意图回答四个问题：**在哪**（哪个功能、请求第几步）、**要保证什么**、
**不保证会怎样**（具体后果）、**来源**（issue / 上游仓库 / 本次排查）。

| 状态 | 含义 | 机检 |
|---|---|---|
| 通过 | 行为已实现，有**离线**用例锁住 | 必须至少一条用例挂到 `P-<本意图号>.*` |
| 在线通过 | 只有在线用例能验证（真实 nginx/uWSGI 或真实上游） | 必须至少一条用例挂到 `P-<本意图号>.*` |
| 待补 | 行为已实现，但没有用例锁住 | 不许有用例指向 |
| 未修 | 行为缺失或有问题 | 不许有用例指向 |

用例不标意图。用例在 `def test_...` **上一行**写 `# 性质：P-<意图号>.<序号> <一句话>`，
编号里的意图号回指到本文件；本文件只记要保证什么、为什么、来源、状态。

## 功能索引

| 功能 | 入口 | 代码 |
|---|---|---|
| F1 URL 识别 | `GET/POST /<github url>` | `app/main.py` `check_url` / `exp1..exp4` |
| F2 访问控制 | 同上 | `white_list` / `black_list` / `pass_list` |
| F3 代理透传 | `proxy()` | `app/main.py:161` |
| F4 重定向改写 | `proxy()` 的 `Location` 分支 | `app/main.py:181` |
| F5 大文件放行 | `Content-Length > size_limit` | `app/main.py:174` |
| F6 失败兜底 | `except Exception` | `app/main.py:188` |
| F7 首页/静态 | `GET /`、`/favicon.ico` | `app/main.py` index 分支 |
| F8 流式读取 | `iter_content` | `app/main.py:76` |
| F9 部署侧缓冲/队列 | nginx + uWSGI | 见 `tests/integration/ACCEPTANCE.md` |

## INT-01 只代理 GitHub 的已知路径形态
- 维度：安全
- 在哪：F1，`check_url()` 的 `exp1`–`exp4`
- 要保证：只有 `releases/download`、`archive/`、`blob/`、`raw/`、`info/refs`、`git-*` 等形态被接受，其他一律 403
- 为什么：接受任意路径等于把代理变成开放转发器，WAF 之外多一个可被滥用的出口
- 来源：上游 `hunshcn/gh-proxy` 的 `check_url`；https://github.com/opensourceways/gh-proxy/issues/2
- 状态：通过

## INT-02 黑名单优先于白名单
- 维度：安全
- 在哪：F2，`main()` 里白名单判定之后
- 要保证：白名单先收敛范围，再按黑名单逐条拒绝；黑名单支持 `*` 通配仓库；命中返回 403 且不进代理
- 为什么：白名单只做范围收敛，真正要拦的仓库必须在黑名单里；顺序反了会把黑名单仓库放进来
- 来源：https://github.com/opensourceways/gh-proxy/issues/2
- 状态：通过

## INT-03 pass_list 命中直接 302，不进代理
- 维度：性能
- 在哪：F2/F4
- 要保证：pass_list 命中的请求只做重定向（jsdelivr 或原地址），不发起上游请求
- 为什么：这些仓库走 CDN 更快，代理它们只会占用 worker
- 来源：上游 README 的 pass_list 说明
- 状态：通过

## INT-04 透传保持状态码与上游头，剥掉客户端 Host
- 维度：功能
- 在哪：F3，`proxy()`
- 要保证：状态码、`Content-Length`、其余上游头原样回传；发给上游的请求不带客户端 `Host`
- 为什么：带客户端 Host 会被 GitHub 当成未知虚拟主机，返回错误页；改状态码会让 404 变成 200
- 来源：https://github.com/opensourceways/gh-proxy/issues/2
- 状态：通过

## INT-05 保留 query string
- 维度：功能
- 在哪：F3，URL 拼接 `request.url.replace(request.base_url, '', 1)`
- 要保证：`?ref=xxx` 等查询参数原样带到上游
- 为什么：release 资产签名、raw 的 ref 参数都在 query 里，丢掉就拿到 404
- 来源：https://github.com/opensourceways/gh-proxy/issues/2
- 状态：通过

## INT-06 Location 指向上游时改写为相对代理路径
- 维度：功能
- 在哪：F4
- 要保证：上游返回的 `Location` 若仍属于 GitHub，改写成 `/`+URL，让客户端继续走代理；外域则跟随一次
- 为什么：不改写会把客户端直接甩到 github.com，绕过代理也绕过访问控制
- 来源：https://github.com/opensourceways/gh-proxy/issues/2
- 状态：通过

## INT-07 jsdelivr 模式改写 blob/raw
- 维度：功能
- 在哪：F4，`jsdelivr` 开关
- 要保证：`blob` 改写成 `@` 形态、`github.com`/`raw.githubusercontent.com` 换成 `cdn.jsdelivr.net/gh`
- 为什么：国内访问 jsdelivr 更快，改写错了会 404 而不是慢
- 来源：上游 README 的 jsdelivr 说明
- 状态：通过

## INT-08 超过 size_limit 的请求 302 到上游
- 维度：性能
- 在哪：F5
- 要保证：上游 `Content-Length` 超过 `size_limit` 时返回 302，不占用 worker 拉全量
- 为什么：大文件走代理会长期占住 worker，302 让客户端直连 CDN
- 来源：上游 issue #8 与 `size_limit` 注释
- 状态：通过

## INT-09 上游 HTTP 错误原样透传
- 维度：功能
- 在哪：F3，`proxy()` 的 `Response(..., status=r.status_code)`
- 要保证：上游返回的 404/401/403/5xx 状态、body、`Set-Cookie`/`Content-Type` 原样给客户端；
  代理不猜测“不存在的仓库该是 404 还是 401”；只改写 `Location`（见 INT-06）
- 为什么：401 与 404 的区别由 GitHub 决定——git 智能 HTTP 对不存在的仓库故意返回 401
  （`Repository not found.`）以防枚举私有仓库；代理想象一个状态码，客户端就无法区分
  “仓库不存在”“需要认证”“代理挂了”
- 来源：https://github.com/opensourceways/ascend-ci-deployment/issues/2478
  （4k 缓冲把 401/404 的 4.6KB 响应头吞成 502）
- 状态：通过

## INT-10 首页与 favicon 可用
- 维度：功能
- 在哪：F7
- 要保证：`GET /` 返回落地页；`/favicon.ico` 返回图标；带 query 的首页 302 到路径形态
- 为什么：探针与人工排查都先打首页，404 会被误判成服务挂了
- 来源：https://github.com/opensourceways/gh-proxy/issues/2
- 状态：通过

## INT-11 流式读取只允许消费一次
- 维度：功能
- 在哪：F8，`iter_content`
- 要保证：带内容的流按 `chunk_size` 切片；已消费的流再读抛错，而不是静默返回空
- 为什么：静默空响应会让客户端拿到 0 字节却以为成功
- 来源：上游 `app/main.py` 的 `iter_content`
- 状态：通过

## INT-12 拿不到上游响应时由代理返回错误
- 维度：功能
- 在哪：F6，`proxy()` 的 `except Exception`
- 要保证：`requests` 抛异常时返回 500 + `server error`，body 不含异常文本，
  异常类型记入 stderr；不抛栈、不伪装成 200
- 为什么：抛栈会被 nginx 记成 upstream 错误、客户端拿到无法解释的断连；返回 200 会让
  客户端把被截断的 body 当成成功；而 `str(e)` 含上游 URL 的 path 与 query，
  回显会把客户端带来的 token 写进响应体（INT-17，P-12.1 的反例）
- 来源：https://github.com/opensourceways/gh-proxy/issues/2
- 状态：通过
- 待定：语义上 502（Bad Gateway）更准确，改成 502 属对外行为变更，需要单独评估

## INT-13 真实上游的 401/404 语义原样透传
- 维度：功能
- 在哪：F3，`proxy()` 的透传路径（INT-09 的真实上游版本）
- 要保证：对真实 github.com，不存在的仓库在 `info/refs` 上得到 401、在 raw 路径上得到 404，
  状态与上游文案原样到达客户端（401 文案会随 User-Agent/凭据变化，实测本机是
  `Invalid username or token...`、线上部署是 `Repository not found.`）
- 为什么：离线用例用假响应证明了“不改状态码”，但 401/404 到底由谁决定、GitHub 会不会
  在某些路径上返回重定向，只有真上游能证明；写死成 404 的实现在离线层可能全绿
- 来源：https://github.com/opensourceways/gh-proxy/issues/1（O3 实测）
- 状态：在线通过

## INT-14 回源请求不注入 requests 的默认头
- 维度：功能
- 在哪：F3，`proxy()` 构造 `r_headers` 之前；`app/main.py:52` 把 `requests.sessions.default_headers` 换成空映射
- 要保证：回源请求不补 `Accept: */*` 等 requests 默认头，客户端自己带来的头原样保留
- 为什么：GitHub 按 User-Agent 与 Accept 决定响应与限流口径；代理补上的默认头会让所有客户端在上游看起来是同一个程序，排查“某个客户端被限流”时无从区分
- 来源：`app/main.py:52`；INT-13 记录 401 文案随 User-Agent 变化
- 状态：通过
- 待定：传输层（urllib3）仍会补 `User-Agent: python-urllib3/x` 与 `Accept-Encoding: identity`，本条只锁 requests 层；重写后要重新确认新客户端库会补什么

## INT-15 路径里的 `https://` 被折叠后仍还原再回源
- 维度：功能
- 在哪：F1/F3，`handler()` 的 `u.replace('s:/', 's://', 1)`（`app/main.py:121`）与 `proxy()` 的两处 `https:/` 还原（`app/main.py:155`、`app/main.py:169`）
- 要保证：上游服务器把 `//` 折叠成 `/` 之后，代理仍把回源地址还原成 `https://`
- 为什么：不还原会把回源地址变成 `https:/github.com/...`，请求打到 GitHub 根路径，客户端拿到 404，看起来像仓库不存在而不是代理坏了
- 来源：`app/main.py:121` 的注释「uwsgi 会将 // 传递为 /」
- 状态：通过
- 待定：换成 `proxy_pass` 后 nginx 是否仍折叠未实测（默认 `merge_slashes on`）

## INT-16 回源保持上游证书校验
- 维度：安全
- 在哪：F3，`proxy()` 调用 `requests.request(...)` 的参数（`app/main.py:171`）
- 要保证：回源不传 `verify=False`，上游证书校验保持开启
- 为什么：关掉校验等于允许中间人替换 GitHub 的响应，代理会把伪造内容当成官方资产转给 CI，clone 下来的代码不再可信
- 来源：`app/main.py:171` 的调用参数
- 状态：通过

## INT-17 客户端带来的凭据不写进响应体与日志
- 维度：安全
- 在哪：F3/F6，`proxy()` 的异常分支（`app/main.py:189-191`）与后续新增的访问日志
- 要保证：`Authorization`、URL 里的 userinfo、query 里的 token 不出现在响应体与任何日志字段里
- 为什么：README 文档化了 `https://user:TOKEN@ghproxy.com/...` 的用法，凭据进了日志就会被采集进日志系统长期留存，泄露后只能轮换 token
- 来源：上游 README 的私有仓库用法
- 状态：未修
- 待定（2026-12-14 更新）：
  - 响应体一侧**已修**：INT-12 的兜底分支不再回显 `str(e)`，P-12.1 由 violation 转绿；
  - 日志一侧**未修**：镜像主配置 `log_format main` 含 `"$request"`、
    `access_log /var/log/nginx/access.log main;`，query 里的 token 会进访问日志。
    部署只覆盖 `conf.d/nginx.conf`，不覆盖主配置；生产是否另作覆盖本次未核实。
    要修需改 nginx 日志格式（部署侧），不在 `app/`。

## INT-18 回源占用有上界（超时 + 速率下限）
- 维度：性能
- 在哪：F3，`proxy()` 的 `requests.request(...)`（`app/main.py:171`）与 `generate()`（`app/main.py:177-179`）
- 要保证：上游不回首字节、涓流或中途停滞时，代理在有界时间内结束该请求并释放上游连接，不能只靠“两次读之间”的读超时
- 为什么：占用无上界时 worker 会被逐个吃掉，池子耗尽后所有请求排队，nginx 60s 后集体 504、队列满后毫秒级 502，事故会一直持续到上游恢复
- 来源：https://github.com/opensourceways/backlog/issues/3376
- 状态：未修

## INT-19 并发有上限，超限快速失败
- 维度：性能
- 在哪：F3，代理入口
- 要保证：同时在途的代理请求数有显式上限，超限立即返回 503，不排队、不堆叠到 60s
- 为什么：没有上限时上游挂起会让在途请求无界增长，最终耗尽 fd 与内存；排队等满 60s 只会让客户端和 worker 一起耗着
- 来源：https://github.com/opensourceways/backlog/issues/3376
- 状态：未修

## INT-20 上游连接复用
- 维度：性能
- 在哪：F3，`proxy()` 的回源调用（`app/main.py:171`）
- 要保证：到 GitHub 的连接由长生命周期连接池复用，不为每个请求新建 TCP 与 TLS
- 为什么：每请求重新握手会把往返与 TLS 握手加到每个请求上，`info/refs` 这类小请求的延迟被放大，GitHub 侧连接数也成倍增长
- 来源：`app/main.py:171` 每次调用 `requests.request` 都新建 Session
- 状态：未修

## INT-21 客户端断开时释放上游
- 维度：性能
- 在哪：F3，`proxy()` 的流式响应（`app/main.py:177-188`）
- 要保证：客户端断开后，代理取消或关闭对应的上游请求，不继续下载
- 为什么：nginx 的读超时只关 nginx 与应用之间那条连接，不会取消应用对 GitHub 的调用；不释放的话每次客户端放弃都会在上游留下一个继续跑的请求
- 来源：https://github.com/opensourceways/backlog/issues/3376
- 状态：未修

## INT-22 响应体按块转发，不整体缓冲
- 维度：性能
- 在哪：F3/F8，`proxy()` 的 `generate()`（`app/main.py:177-179`）与 `iter_content`（`app/main.py:67-107`）
- 要保证：回源响应只按块读取并按块转发，不整体读进内存（`content` / `text` 这类整体读取接口不被调用）
- 为什么：整体缓冲会把整个响应读进内存再发，826MB 这种响应会直接撑爆容器内存，客户端也要等全部收完才看到第一个字节
- 来源：`app/main.py:177-179` 的分块产出
- 状态：通过
- 待定：用例按 `requests` 的响应接口写假上游，重写后要换成新客户端库的等价假响应；「首字节早于整体收完」这条只有真实大资产能证明，本地与 CI 的链路速度差两个数量级，不适合做门禁

## 维度索引

| 维度 | 意图 | 说明 |
|---|---|---|
| 功能 | INT-04、05、06、07、09、10、11、12、13、14、15 | 代理语义与等价性，重写后必须原样保住 |
| 安全 | INT-01、02、16、17 | 开放转发器闸门、访问控制、证书校验、凭据不外泄 |
| 性能 | INT-03、08、18、19、20、21、22 | 带宽与占用；18~21 是重写要交付的，22 已有在线用例 |
