# 性质（SPEC）

一条性质一节，四段式：**条件 / 假设 / 界限 / 结论**。
`scripts/formal_check.py` 读本文件的 `被建模文件` 与 `blob` 两行做 STALE 比对，
并按本节声明的界限枚举；结论由脚本打印，不写回本文件（是否写回待定，见设计 §10）。

本文件当前只有一条性质，它是**让循环跑起来的最小样例**，不是设计 D5 的"第一批性质"——
入选标准与工具仍未定（设计 D5、§10）。

---

## P-08.1 上游 `Content-Length` 超过 `size_limit` 才 302

- 意图：INT-08
- 模型：`scripts/formal_check.py`（有界枚举，不是定理证明）
- 被建模文件：`app/main.py`
- blob：`8747290c77fbd714028bb9163263b2139d3bdcfc`

### 条件

上游响应带 `Content-Length` 头；`size_limit` 取 10；请求路径为
`/github.com/octocat/Hello-World/archive/master.zip`（`check_url` 接受）。

### 假设

- `proxy()` 只根据 `Content-Length` 与 `size_limit` 决定是否 302，不看 body、不看状态码；
- 上游状态固定 200，body 长度取 `min(Content-Length, 64)`；
- 客户端只读状态码（`stream=True`），不读 body；
- 不建模：无 `Content-Length`（chunked）响应、并发、超时、真实上游。

### 界限

`Content-Length` ∈ {0, 1, …, 64} ∪ {1000000, 1000000000}，共 67 个取值；
单次枚举总时限 30 秒（`--deadline` 可改）。

### 结论

三态之一，由 `scripts/formal_check.py` 打印：

| 结论 | 含义 | 退出码 |
|---|---|---|
| violation | 界限内存在使性质为假的取值，打印反例 | 1 |
| stale | `app/main.py` 的 blob 与上面记录的不一致 | 2 |
| 界限内通过 | 67 个取值全部满足 | 0 |
| 无结论 | 超时没跑完 | 0，但打印告警 |

性质本身：对界限内每个 `Content-Length`，响应状态码为 302 **当且仅当**
`Content-Length > size_limit`。
