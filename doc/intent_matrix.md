# 意图用例矩阵（自动生成，勿手改）

生成：`python scripts/intent_matrix.py --write`
校验：`python scripts/intent_matrix.py --check`（CI 跑它，手改或忘记重新生成都会红）

| 意图 | 标题 | 状态 | 用例 |
|---|---|---|---|
| INT-01 | 只代理 GitHub 的已知路径形态 | 通过 | `test_check_url.py::test_check_url_accepts_github_paths`<br>`test_check_url.py::test_check_url_rejects_unknown_shapes`<br>`test_handler.py::test_invalid_path_is_rejected` |
| INT-02 | 黑名单优先于白名单 | 通过 | `test_handler.py::test_black_list_blocks_repo`<br>`test_handler.py::test_black_list_supports_wildcard_repo`<br>`test_handler.py::test_white_list_blocks_unlisted_repo` |
| INT-03 | pass_list 命中直接 302，不进代理 | 通过 | `test_handler.py::test_pass_list_redirects_instead_of_proxying` |
| INT-04 | 透传保持状态码与上游头，剥掉客户端 Host | 通过 | `test_proxy.py::test_proxy_passes_through_body_status_and_headers`<br>`test_proxy.py::test_proxy_strips_incoming_host_header` |
| INT-05 | 保留 query string | 通过 | `test_proxy.py::test_proxy_keeps_query_string` |
| INT-06 | Location 指向上游时改写为相对代理路径 | 通过 | `test_proxy.py::test_internal_location_is_rewritten_to_relative_proxy_path`<br>`test_proxy.py::test_external_location_is_followed_once` |
| INT-07 | jsdelivr 模式改写 blob/raw | 通过 | `test_handler.py::test_jsdelivr_redirects_blob_urls`<br>`test_handler.py::test_jsdelivr_redirects_raw_urls` |
| INT-08 | 超过 size_limit 的请求 302 到上游 | 通过 | `test_proxy.py::test_proxy_redirects_when_content_length_exceeds_limit` |
| INT-09 | 上游 HTTP 错误原样透传 | 通过 | `test_proxy.py::test_upstream_http_error_is_passed_through` |
| INT-10 | 首页与 favicon 可用 | 通过 | `test_handler.py::test_index_redirects_query_to_path`<br>`test_handler.py::test_index_serves_landing_page`<br>`test_handler.py::test_favicon_is_served` |
| INT-11 | 流式读取只允许消费一次 | 通过 | `test_proxy.py::test_iter_content_slices_consumed_body`<br>`test_proxy.py::test_iter_content_rejects_consumed_stream` |
| INT-12 | 拿不到上游响应时由代理返回错误 | 通过 | `test_proxy.py::test_upstream_error_becomes_500_with_message` |

共 12 条意图，22 条用例。
