# -*- coding: utf-8 -*-
"""改坏登记表：每条意图的哪一句、用哪条用例锁、把代码改坏成什么样它必须变红。

一行 = 意图里的一句原文 + 一条用例 + 一次改坏。改坏用 `find` → `replace`，
`find` 必须在 `app/main.py` 里恰好出现一次，否则登记行静默失效。

检查命令：`python scripts/mutation_check.py`。
它要求：不改坏时用例全绿；改坏后用例变红；`find` 唯一。
"""

ROWS = [
    {
        "intent": "INT-04",
        "clause": "发给上游的请求不带客户端 `Host`",
        "find": "        r_headers.pop('Host')",
        "replace": "        pass",
        "must_fail": "tests/test_proxy.py::test_proxy_strips_incoming_host_header",
    },
    {
        "intent": "INT-08",
        "clause": "上游 `Content-Length` 超过 `size_limit` 时返回 302",
        "find": "int(r.headers['Content-length']) > size_limit",
        "replace": "int(r.headers['Content-length']) < size_limit",
        "must_fail": "tests/test_proxy.py::test_proxy_redirects_when_content_length_exceeds_limit",
    },
    {
        "intent": "INT-09",
        "clause": "`requests` 抛异常时返回 `500` + `server error <msg>`",
        "find": "        return Response('server error ' + str(e), status=500, headers=headers)",
        "replace": "        raise",
        "must_fail": "tests/test_proxy.py::test_upstream_error_becomes_500_with_message",
    },
    {
        "intent": "INT-06",
        "clause": "上游返回的 `Location` 若仍属于 GitHub，改写成 `/`+URL",
        "find": "                headers['Location'] = '/' + _location",
        "replace": "                headers['Location'] = _location",
        "must_fail": "tests/test_proxy.py::test_internal_location_is_rewritten_to_relative_proxy_path",
    },
    {
        "intent": "INT-02",
        "clause": "黑名单支持 `*` 通配仓库；命中返回 403 且不进代理",
        "find": "                return Response('Forbidden by black list.', status=403)",
        "replace": "                return Response('Forbidden by black list.', status=401)",
        "must_fail": "tests/test_handler.py::test_black_list_blocks_repo",
    },
    {
        "intent": "INT-07",
        "clause": "`blob` 改写成 `@` 形态、`github.com`/`raw.githubusercontent.com` 换成 `cdn.jsdelivr.net/gh`",
        "find": "        u = u.replace('/blob/', '@', 1).replace('github.com', 'cdn.jsdelivr.net/gh', 1)",
        "replace": "        u = u.replace('/blob/', '@', 1)",
        "must_fail": "tests/test_handler.py::test_jsdelivr_redirects_blob_urls",
    },
]
