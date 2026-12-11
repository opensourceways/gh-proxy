# 测试用例设计（场景 × 用例 × 断言）

矩阵把 [scenario_model.md](./scenario_model.md) 的每个场景落到具体用例。
表格里的 `tests/xxx.py::test_xxx` 由 `tests/test_doc_traceability.py` 校验存在（M1），
写错函数名会让 CI 变红。

状态：`绿` = 离线用例，CI 每次跑通过。

## C1 URL 识别

| 场景 | 用例 | 断言要点 | 状态 |
|---|---|---|---|
| S1.1 | `tests/test_check_url.py::test_check_url_accepts_github_paths` | 5 类 URL 全部命中，author/repo 解析正确 | 绿 |
| S1.2 | `tests/test_check_url.py::test_check_url_rejects_unknown_shapes` | 站外域、缺 repo、纯 host 全部 `False` | 绿 |
| S1.2 | `tests/test_handler.py::test_invalid_path_is_rejected` | 403 `Invalid input.` | 绿 |

## C2 访问控制

| 场景 | 用例 | 断言要点 | 状态 |
|---|---|---|---|
| S2.1 | `tests/test_handler.py::test_black_list_blocks_repo` | 精确匹配 403 | 绿 |
| S2.1 | `tests/test_handler.py::test_black_list_supports_wildcard_repo` | `*/repo` 403 | 绿 |
| S2.2 | `tests/test_handler.py::test_white_list_blocks_unlisted_repo` | 白名单外 403 | 绿 |
| S2.3 | `tests/test_handler.py::test_pass_list_redirects_instead_of_proxying` | 302 回原 URL，query 保留 | 绿 |

## C3 代理语义

| 场景 | 用例 | 断言要点 | 状态 |
|---|---|---|---|
| S3.1 | `tests/test_proxy.py::test_proxy_passes_through_body_status_and_headers` | 206 / 自定义头 / body 原样 | 绿 |
| S3.2 | `tests/test_proxy.py::test_proxy_keeps_query_string` | 上游 URL 带 `?token=` | 绿 |
| S3.3 | `tests/test_proxy.py::test_proxy_strips_incoming_host_header` | 转发头无 `Host` | 绿 |
| S3.1 | `tests/test_proxy.py::test_iter_content_slices_consumed_body` | 10KB 分片逻辑：`b"abcdef"` → `[b"abc", b"def"]` | 绿 |

## C4 重定向策略

| 场景 | 用例 | 断言要点 | 状态 |
|---|---|---|---|
| S4.1 | `tests/test_handler.py::test_jsdelivr_redirects_blob_urls` | 302 到 `cdn.jsdelivr.net/gh/...@main/...` | 绿 |
| S4.2 | `tests/test_handler.py::test_jsdelivr_redirects_raw_urls` | 302 到 jsDelivr，保留 `@ref` | 绿 |
| S4.3 | `tests/test_proxy.py::test_proxy_redirects_when_content_length_exceeds_limit` | 302 回原 URL | 绿 |
| S4.4 | `tests/test_proxy.py::test_internal_location_is_rewritten_to_relative_proxy_path` | `Location` 改成 `/<原 URL>` | 绿 |
| S4.5 | `tests/test_proxy.py::test_external_location_is_followed_once` | 跟随一次，上游被调用两次 | 绿 |

## C5 失败兜底

| 场景 | 用例 | 断言要点 | 状态 |
|---|---|---|---|
| S5.1 | `tests/test_proxy.py::test_upstream_error_becomes_500_with_message` | 500 + `server error <原因>` | 绿 |
| S5.2 | `tests/test_proxy.py::test_iter_content_rejects_consumed_stream` | 抛 `StreamConsumedError` | 绿 |

## C6 首页与静态资源

| 场景 | 用例 | 断言要点 | 状态 |
|---|---|---|---|
| S6.1 | `tests/test_handler.py::test_index_serves_landing_page` | 200 + 首页内容 | 绿 |
| S6.2 | `tests/test_handler.py::test_index_redirects_query_to_path` | 302 到 `/<url>` | 绿 |
| S6.3 | `tests/test_handler.py::test_favicon_is_served` | 200 + `image/vnd.microsoft.icon` | 绿 |

## C7 并发与 worker 饱和（在线）

| 场景 | 用例 | 断言要点 | 状态 |
|---|---|---|---|
| S7.1 | `tests/integration/test_queue_limit.py::test_burst_over_workers_never_hangs` | workers+2 并发请求在预算内结束，状态 ∈ {200,504,502} | 在线 |
| S7.2 | `tests/integration/test_queue_limit.py::test_service_recovers_after_burst` | 突发后 30s 内恢复 200 | 在线 |

## C8 安全

| 场景 | 用例 | 断言要点 | 状态 |
|---|---|---|---|
| S8.1 | `tests/test_security.py::test_upstream_tls_verification_is_not_disabled` | 回源 kwargs 里没有 `verify=False` | 绿 |
| S8.2 | （未修，无用例） | 响应体与日志字段不含 `Authorization` / userinfo / query token | 待实现 |

## C9 性能

| 场景 | 用例 | 断言要点 | 状态 |
|---|---|---|---|
| S9.1 | （未修，无用例） | 上游静默时有界结束并释放连接 | 待实现 |
| S9.2 | （未修，无用例） | 涓流时速率下限触发 | 待实现 |
| S9.3 | （未修，无用例） | 超限立即 503，不排队 | 待实现 |
| S9.4 | （未修，无用例） | 客户端断开后上游被释放 | 待实现 |
| S9.5 | （未修，无用例） | 连接池复用，不每次握手 | 待实现 |
| S9.6 | `tests/test_performance.py::test_response_body_is_streamed_not_buffered` | 假上游禁止整体读取，整体读则 500；正常流式则 200 且字节完整 | 绿 |

## 已知缺口

| 缺口 | 处理 |
|---|---|
| 真实 GitHub 链路、私有仓库 token、大文件 | 需外网与凭证，属在线用例；单测只验证逻辑 |
| nginx / uWSGI 超时与 buffer | 属 `ascend-ci-deployment/manifests/gh-proxy`，部署层验证 |
| `index.js`（CF Worker） | 独立实现，未纳入 |
| 回源超时 / 速率下限 / 并发上限 / 断开释放 / 连接复用 | 未实现，按 INT-18~21 登记为「未修」，实现前不挂用例 |
