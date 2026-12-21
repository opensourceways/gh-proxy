# -*- coding: utf-8 -*-
"""改坏登记表：每条性质的哪一句、用哪条用例锁、把代码改坏成什么样它必须变红。

一行 = 性质（用例上方 `# 性质：S1-01` 声明）+ 一条用例 + 一次改坏。改坏用 `find` → `replace`，
`find` 必须在 `app/main.py` 里恰好出现一次，否则登记行静默失效。

检查命令：`python scripts/mutation_check.py`。
它要求：不改坏时用例全绿；改坏后用例变红；`find` 唯一。
"""

ROWS = [
    {
        "property": "S1-01",
        "clause": "发给上游的请求不带客户端 `Host`",
        "find": "            r_headers.pop(key)",
        "replace": "            pass",
        "why_no_unit": "Host 头是否被剥只能在入口处看上游收到了什么，proxy() 内部拿不到原始请求头",
        "must_fail": "tests/test_proxy.py::test_proxy_strips_incoming_host_header",
    },
    {
        "property": "S1-10",
        "clause": "上游 `Content-Length` 超过 `size_limit` 时返回 302",
        "find": "        if content_length is not None and content_length > size_limit:",
        "replace": "        if content_length is not None and content_length < size_limit:",
        "why_no_unit": "size_limit 分支只在有上游响应头时触发，构造响应头比直接调 proxy() 更接近真实路径",
        "must_fail": "tests/test_proxy.py::test_proxy_redirects_when_content_length_exceeds_limit",
    },
    {
        "property": "S2-09",
        "clause": "`requests` 抛异常时返回 500 + `server error`",
        "find": "        detail = _redact(str(e))",
        "replace": "        detail = str(e)",
        "why_no_unit": "兜底分支由 requests 抛异常触发，入口层才能同时断言状态码与 body",
        "must_fail": "tests/test_proxy.py::test_upstream_error_becomes_500_with_message",
    },
    {
        "property": "S1-06",
        "clause": "上游返回的 `Location` 若仍属于 GitHub，改写成 `/`+URL",
        "find": "                headers['Location'] = '/' + _location",
        "replace": "                headers['Location'] = _location",
        "why_no_unit": "Location 改写依赖上游返回头与 check_url，入口层才能同时观察改写结果",
        "must_fail": "tests/test_proxy.py::test_internal_location_is_rewritten_to_relative_proxy_path",
    },
    {
        "property": "S2-04",
        "clause": "黑名单支持 `*` 通配仓库；命中返回 403 且不进代理",
        "find": "                return Response('Forbidden by black list.', status=403)",
        "replace": "                return Response('Forbidden by black list.', status=401)",
        "why_no_unit": "黑名单判定与 403 响应在同一个入口函数里，没有可单独调用的公开函数",
        "must_fail": "tests/test_handler.py::test_black_list_blocks_repo",
    },
    {
        "property": "S1-08",
        "clause": "`blob` 改写成 `@` 形态、`github.com`/`raw.githubusercontent.com` 换成 `cdn.jsdelivr.net/gh`",
        "find": "        u = u.replace('/blob/', '@', 1).replace('github.com', 'cdn.jsdelivr.net/gh', 1)",
        "replace": "        u = u.replace('/blob/', '@', 1)",
        "why_no_unit": "jsdelivr 分支的输入是请求 URL 字符串，入口层才能覆盖 check_url 与改写顺序",
        "must_fail": "tests/test_handler.py::test_jsdelivr_redirects_blob_urls",
    },
    {
        "property": "S1-20",
        "clause": "回源请求不补 `Accept: */*` 等 requests 默认头",
        "find": "requests.sessions.default_headers = lambda: CaseInsensitiveDict()",
        "replace": "requests.sessions.default_headers = lambda: CaseInsensitiveDict({'Accept': '*/*'})",
        "why_no_unit": "默认头是在 requests 的 prepare 阶段合并的，只有走入口层并用真实 prepare_request 才能看到合并结果",
        "must_fail": "tests/test_functional_equivalence.py::test_requests_default_headers_are_not_injected_into_upstream",
    },
    {
        "property": "S1-21",
        "clause": "上游服务器把 `//` 折叠成 `/` 之后，代理仍把回源地址还原成 `https://`",
        "find": "u = u.replace('s:/', 's://', 1)",
        "replace": "pass",
        "why_no_unit": "折叠补偿发生在 handler() 的 URL 规整阶段，没有可单独调用的公开函数",
        "must_fail": "tests/test_functional_equivalence.py::test_collapsed_double_slash_is_restored_before_upstream",
    },
    {
        "property": "S2-08",
        "clause": "回源不传 `verify=False`，上游证书校验保持开启",
        "find": "            stream=True, allow_redirects=allow_redirects)",
        "replace": "            stream=True, allow_redirects=allow_redirects, verify=False)",
        "why_no_unit": "verify 是回源调用的关键字参数，只能在入口层抓 kwargs 断言",
        "must_fail": "tests/test_security.py::test_upstream_tls_verification_is_not_disabled",
    },
    {
        "property": "S1-22",
        "clause": "回源响应只按块读取并按块转发，不整体读进内存（`content` / `text` 这类整体读取接口不被调用）",
        "find": "        response = Response(stream, headers=headers, status=r.status_code)",
        "replace": "        response = Response(r.content, headers=headers, status=r.status_code)",
        "why_no_unit": "整体读取发生在 proxy() 的响应构造处，只有入口层才能同时断言状态码与字节完整性",
        "must_fail": "tests/test_performance.py::test_response_body_is_streamed_not_buffered",
    },
    {
        "property": "S2-09",
        "clause": "访问日志的 `error_detail` 不带客户端凭据（与 500 body 同一套 `_redact`）",
        "find": "    return None, _redact('%s: %s' % (name, text) if text else name)",
        "replace": "    return None, '%s: %s' % (name, text) if text else name",
        "unit": "tests/test_observability.py::ObservabilityTest::test_error_detail_in_log_is_redacted",
        "must_fail": "tests/test_observability.py::ObservabilityTest::test_error_detail_in_log_is_redacted",
    },
    {
        "property": "S6-01",
        "clause": "非法或缺失的 `X-Request-Id` 被替换成新 id，并回写到响应头",
        "find": "    if not REQUEST_ID_RE.match(rid):",
        "replace": "    if False and not REQUEST_ID_RE.match(rid):",
        "unit": "tests/test_observability.py::ObservabilityTest::test_invalid_request_id_is_replaced",
        "must_fail": "tests/test_observability.py::ObservabilityTest::test_invalid_request_id_is_replaced",
    },
    {
        "property": "S6-02",
        "clause": "每个请求恰好写一行访问日志（流式路径也不能漏写）",
        "find": "        _write_access_log(fields)",
        "replace": "        pass  # 流式结束时漏写日志",
        "unit": "tests/test_observability.py::ObservabilityTest::test_normal_stream_is_ok",
        "must_fail": "tests/test_observability.py::ObservabilityTest::test_normal_stream_is_ok",
    },
    {
        "property": "S6-03",
        "clause": "`outcome` 由失败阶段决定：dns → `upstream_dns_error`",
        "find": "    'dns': 'upstream_dns_error',",
        "replace": "    'dns': 'upstream_error',",
        "unit": "tests/test_observability.py::ObservabilityTest::test_dns_error_is_classified_by_errno",
        "must_fail": "tests/test_observability.py::ObservabilityTest::test_dns_error_is_classified_by_errno",
    },
]
