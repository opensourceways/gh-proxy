---- MODULE GhProxyWorkers ----
\* gh-proxy 的 worker 占用模型：请求排队 → 占 worker → 上游（可能永远不回）→ 结束。
\*
\* 要检查的不是「能不能扛 2000 并发」（那是 S3 的算术），而是**活性**：
\* 上游永不响应时，worker 会不会被永久占住、队列会不会永远不动。
\* 这正是 backlog#3376 讲的事故形态，也是 `app/main.py` 现在没有超时的后果。
\*
\* 两个配置：
\*   fair.cfg     TimeoutEnabled = TRUE  → 必须通过（这是要实现的代理行为）
\*   nolimit.cfg  TimeoutEnabled = FALSE → 必须失败（复现当前实现的事故）
\* 第二份跑不出失败，说明模型没在检查活性。

EXTENDS Naturals, FiniteSets

CONSTANTS
  Workers,        \* worker 数（UWSGI_PROCESSES）
  Requests,       \* 请求集合
  TimeoutEnabled, \* 代理是否给回源设超时
  UpstreamSlow    \* 上游是否可能永不响应

VARIABLES
  queue,          \* 等待 worker 的请求
  inFlight,       \* 占着 worker 的请求
  hung,           \* 占着 worker 且上游永不回（inFlight 的子集）
  served,         \* 成功结束
  failed          \* 由代理超时结束（504）

vars == <<queue, inFlight, hung, served, failed>>

TypeOK ==
  /\ queue \subseteq Requests
  /\ inFlight \subseteq Requests
  /\ hung \subseteq inFlight
  /\ served \subseteq Requests
  /\ failed \subseteq Requests
  /\ queue \cap inFlight = {}
  /\ served \cap failed = {}
  /\ (queue \cup inFlight \cup served \cup failed) = Requests
  /\ Cardinality(served) + Cardinality(failed)
     + Cardinality(queue) + Cardinality(inFlight) = Cardinality(Requests)

Init ==
  /\ queue = Requests
  /\ inFlight = {}
  /\ hung = {}
  /\ served = {}
  /\ failed = {}

\* 有空闲 worker 就接一个请求
Admit ==
  /\ queue # {}
  /\ Cardinality(inFlight) < Workers
  /\ \E r \in queue :
       /\ queue' = queue \ {r}
       /\ inFlight' = inFlight \cup {r}
       /\ UNCHANGED <<hung, served, failed>>

\* 上游返回，请求结束
Respond ==
  /\ \E r \in inFlight \ hung :
       /\ inFlight' = inFlight \ {r}
       /\ served' = served \cup {r}
       /\ UNCHANGED <<queue, hung, failed>>

\* 上游永不返回（只有 UpstreamSlow 时才可能）
Hang ==
  /\ UpstreamSlow
  /\ \E r \in inFlight \ hung :
       /\ hung' = hung \cup {r}
       /\ UNCHANGED <<queue, inFlight, served, failed>>

\* 代理超时：把挂住的请求放掉、归还 worker
Timeout ==
  /\ TimeoutEnabled
  /\ \E r \in hung :
       /\ inFlight' = inFlight \ {r}
       /\ hung' = hung \ {r}
       /\ failed' = failed \cup {r}
       /\ UNCHANGED <<queue, served>>

Next == Admit \/ Respond \/ Hang \/ Timeout

\* 公平性：只要某步一直可做，它最终会做
Spec == Init /\ [][Next]_vars
        /\ WF_vars(Admit)
        /\ WF_vars(Respond)
        /\ WF_vars(Timeout)

Safety == TypeOK

\* 活性：每个请求最终都结束（要么成功，要么被代理判失败），没有永久占用
Liveness == <>(\A r \in Requests : r \in served \/ r \in failed)

====
