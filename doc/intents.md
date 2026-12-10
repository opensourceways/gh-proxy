# 意图（INT）：gh-proxy 要保证的行为，以及为什么

一条意图回答四个问题：**在哪**（哪个功能、请求第几步）、**要保证什么**、
**不保证会怎样**（具体后果）、**来源**（issue / 上游仓库 / 本次排查）。

| 状态 | 含义 | 机检 |
|---|---|---|
| 通过 | 行为已实现，有**离线**用例锁住 | 必须至少一个离线用例指向 |
| 在线通过 | 只有在线用例能验证（真实 nginx/uWSGI 或真实上游） | 不受离线门禁约束 |
| 待补 | 行为已实现，但没有用例锁住 | 不许有用例指向 |
| 未修 | 行为缺失或有问题 | 不许有用例指向 |

用例在 `def test_...` **上一行**写 `# 意图：N`，标记它锁的是哪条。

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
| F9 部署侧缓冲/队列 | nginx + uWSGI | 见 `doc/regression_scenarios.md` |

## INT-01 只代理 GitHub 的已知路径形态

- 在哪：F1，`check_url()` 的 `exp1`–`exp4`
- 要保证：只有 `releases/download`、`archive/`、`blob/`、`raw/`、`info/refs`、`git-*` 等形态被接受，其他一律 403
- 为什么：接受任意路径等于把代理变成开放转发器，WAF 之外多一个可被滥用的出口
- 来源：上游 `hunshcn/gh-proxy` 的 `check_url`；https://github.com/opensourceways/gh-proxy/issues/2
- 状态：通过

## INT-02 黑名单优先于白名单

- 在哪：F2，`main()` 里白名单判定之后
- 要保证：白名单先收敛范围，再按黑名单逐条拒绝；黑名单支持 `*` 通配仓库；命中返回 403 且不进代理
- 为什么：白名单只做范围收敛，真正要拦的仓库必须在黑名单里；顺序反了会把黑名单仓库放进来
- 来源：https://github.com/opensourceways/gh-proxy/issues/2
- 状态：通过

## INT-03 pass_list 命中直接 302，不进代理

- 在哪：F2/F4
- 要保证：pass_list 命中的请求只做重定向（jsdelivr 或原地址），不发起上游请求
- 为什么：这些仓库走 CDN 更快，代理它们只会占用 worker
- 来源：上游 README 的 pass_list 说明
- 状态：通过

## INT-04 透传保持状态码与上游头，剥掉客户端 Host

- 在哪：F3，`proxy()`
- 要保证：状态码、`Content-Length`、其余上游头原样回传；发给上游的请求不带客户端 `Host`
- 为什么：带客户端 Host 会被 GitHub 当成未知虚拟主机，返回错误页；改状态码会让 404 变成 200
- 来源：https://github.com/opensourceways/gh-proxy/issues/2
- 状态：通过

## INT-05 保留 query string

- 在哪：F3，URL 拼接 `request.url.replace(request.base_url, '', 1)`
- 要保证：`?ref=xxx` 等查询参数原样带到上游
- 为什么：release 资产签名、raw 的 ref 参数都在 query 里，丢掉就拿到 404
- 来源：https://github.com/opensourceways/gh-proxy/issues/2
- 状态：通过

## INT-06 Location 指向上游时改写为相对代理路径

- 在哪：F4
- 要保证：上游返回的 `Location` 若仍属于 GitHub，改写成 `/`+URL，让客户端继续走代理；外域则跟随一次
- 为什么：不改写会把客户端直接甩到 github.com，绕过代理也绕过访问控制
- 来源：https://github.com/opensourceways/gh-proxy/issues/2
- 状态：通过

## INT-07 jsdelivr 模式改写 blob/raw

- 在哪：F4，`jsdelivr` 开关
- 要保证：`blob` 改写成 `@` 形态、`github.com`/`raw.githubusercontent.com` 换成 `cdn.jsdelivr.net/gh`
- 为什么：国内访问 jsdelivr 更快，改写错了会 404 而不是慢
- 来源：上游 README 的 jsdelivr 说明
- 状态：通过

## INT-08 超过 size_limit 的请求 302 到上游

- 在哪：F5
- 要保证：上游 `Content-Length` 超过 `size_limit` 时返回 302，不占用 worker 拉全量
- 为什么：大文件走代理会长期占住 worker，302 让客户端直连 CDN
- 来源：上游 issue #8 与 `size_limit` 注释
- 状态：通过

## INT-09 上游 HTTP 错误原样透传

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

- 在哪：F7
- 要保证：`GET /` 返回落地页；`/favicon.ico` 返回图标；带 query 的首页 302 到路径形态
- 为什么：探针与人工排查都先打首页，404 会被误判成服务挂了
- 来源：https://github.com/opensourceways/gh-proxy/issues/2
- 状态：通过

## INT-11 流式读取只允许消费一次

- 在哪：F8，`iter_content`
- 要保证：带内容的流按 `chunk_size` 切片；已消费的流再读抛错，而不是静默返回空
- 为什么：静默空响应会让客户端拿到 0 字节却以为成功
- 来源：上游 `app/main.py` 的 `iter_content`
- 状态：通过

## INT-12 拿不到上游响应时由代理返回错误

- 在哪：F6，`proxy()` 的 `except Exception`
- 要保证：`requests` 抛异常时返回 500 + `server error <msg>`，不抛栈、不伪装成 200
- 为什么：抛栈会被 nginx 记成 upstream 错误、客户端拿到无法解释的断连；返回 200 会让
  客户端把被截断的 body 当成成功
- 来源：https://github.com/opensourceways/gh-proxy/issues/2
- 状态：通过
- 待定：语义上 502（Bad Gateway）更准确，改成 502 属对外行为变更，需要单独评估

## INT-13 真实上游的 401/404 语义原样透传

- 在哪：F3，`proxy()` 的透传路径（INT-09 的真实上游版本）
- 要保证：对真实 github.com，不存在的仓库在 `info/refs` 上得到 401、在 raw 路径上得到 404，
  状态与上游文案原样到达客户端（401 文案会随 User-Agent/凭据变化，实测本机是
  `Invalid username or token...`、线上部署是 `Repository not found.`）
- 为什么：离线用例用假响应证明了“不改状态码”，但 401/404 到底由谁决定、GitHub 会不会
  在某些路径上返回重定向，只有真上游能证明；写死成 404 的实现在离线层可能全绿
- 来源：https://github.com/opensourceways/gh-proxy/issues/1（O3 实测）
- 状态：在线通过
