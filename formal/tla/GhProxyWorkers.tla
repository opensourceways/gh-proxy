---- MODULE GhProxyWorkers ----
\* gh-proxy 的 worker 占用模型：请求排队 → 占 worker → 上游（可能永远不回）→ 结束。
\*
\* --- 想证明什么 -----------------------------------------------------------
\*
\* 现实中上游「挂住」有两种死法：
\*   a. 连接被断（RST / FIN）→ `requests` 立刻抛异常，worker 马上释放；
\*   b. 连接还在但对方不回（黑洞）→ 读一直阻塞，直到内核 TCP 重传耗尽（十几分钟）
\*      或干脆一直不返回。这期间 worker 被钉住，接不了新请求。
\* 本模型取的是 b 的最坏情形：一旦 Hang，上游就不再返回。
\*
\* 并发问题出在**顺序**上，测不出来，所以要问：不管动作以什么顺序发生，
\* 「被占用的 worker 最终会不会回到池子里」。
\*
\* 关键事实：nginx 的 60s 超时只断开**客户端**，不会取消 worker 里的回源调用。
\* 所以会出现这样的执行：客户端拿到 504（请求「有结果了」），worker 仍然卡着。
\* 因此这里检查两条性质，而不是一条：
\*
\*   AllAnswered   每个请求最终都有结果（成功 / 代理失败 / 客户端超时 504）
\*   WorkerRelease 被占用的 worker 最终全部释放（inFlight 变空）
\*
\* 只看 AllAnswered 会漏掉事故：真实事故里客户端全都拿到 504，而 worker 全卡死。
\*
\* --- 怎么检查（TLC）-------------------------------------------------------
\*
\* 1. 把系统写成一个状态机：变量（queue / inFlight / hung / served / failed / answered）、
\*    初始状态 Init、以及五条允许的动作（Admit 接单、Respond 上游返回、Hang 上游挂住、
\*    ProxyTimeout 代理自己超时、ClientTimeout nginx 断客户端）。
\* 2. TLC 从 Init 出发，把所有可达状态和所有走法都走一遍。
\* 3. 每到一个状态检查 Safety（不变式）：不许超过 worker 数、不许重复完成、状态集合不重叠。
\* 4. 活性不是看单个状态，而是看能不能永远绕圈：若存在满足公平性的无限执行让
\*    「worker 一直占着」，WorkerRelease 就被违反，TLC 打印这条环。
\*
\* --- 生产已核实（2026-12-15）---------------------------------------------
\*
\* `/etc/uwsgi/uwsgi.ini` 没有 threads，环境变量也没有 UWSGI_THREADS；进程 17 个 =
\* 1 master + 16 worker（CHEAPER_INITIAL=16，上限 PROCESSES=32）。
\* 所以「一个 worker 一次只处理一个请求」这个假设成立，模型不用改。
\* nginx 没有任何 read_timeout 覆盖 → 用默认 60s，与 ClientTimeout 一致。
\*
\* --- 公平性假设为什么必须有 ----------------------------------------------
\*
\* WF_vars(A)：只要动作 A 在某个时刻之后一直可做，就假定它最终会执行。
\* 去掉公平性，系统可以「永远不调度 ProxyTimeout」，那样即使写了超时也证不出释放——
\* 证明会退化成「存在一条赖着不动的执行」，性质就没有意义。
\*
\* --- 两个配置 -------------------------------------------------------------
\*
\*   fair.cfg     TimeoutEnabled = TRUE  → AllAnswered 与 WorkerRelease 都必须成立（要实现的代理）
\*   nolimit.cfg  TimeoutEnabled = FALSE → AllAnswered 成立、WorkerRelease 必须被违反
\*                 （= 当前 app/main.py：回源无超时，客户端靠 nginx 60s 得到 504，worker 卡死）
\* 第二份若 WorkerRelease 也成立，说明模型没在检查 worker 释放，按红处理。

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
  failed,         \* 代理自己判失败（500/502），worker 已释放
  answered        \* 客户端已拿到 504（nginx 60s）；可能仍占着 worker

vars == <<queue, inFlight, hung, served, failed, answered>>

TypeOK ==
  /\ queue \subseteq Requests
  /\ inFlight \subseteq Requests
  /\ hung \subseteq inFlight
  /\ served \subseteq Requests
  /\ failed \subseteq Requests
  /\ answered \subseteq Requests
  /\ queue \cap inFlight = {}
  /\ served \cap failed = {}
  /\ served \cap answered = {}
  /\ failed \cap answered = {}
  /\ Cardinality(inFlight) <= Workers                    \* worker 上限
  /\ (queue \cup inFlight \cup served \cup failed \cup answered) = Requests
  \* answered 可能与 inFlight 重叠（客户端已 504，worker 还占着），所以去重后计数
  /\ Cardinality(served) + Cardinality(failed) + Cardinality(answered \ inFlight)
     + Cardinality(queue) + Cardinality(inFlight) = Cardinality(Requests)

Init ==
  /\ queue = Requests
  /\ inFlight = {}
  /\ hung = {}
  /\ served = {}
  /\ failed = {}
  /\ answered = {}

\* 有空闲 worker 就接一个请求
Admit ==
  /\ queue # {}
  /\ Cardinality(inFlight) < Workers
  /\ \E r \in queue :
       /\ queue' = queue \ {r}
       /\ inFlight' = inFlight \cup {r}
       /\ UNCHANGED <<hung, served, failed, answered>>

\* 上游返回，worker 释放
Respond ==
  /\ \E r \in inFlight \ hung :
       /\ inFlight' = inFlight \ {r}
       /\ served' = served \cup {r}
       /\ UNCHANGED <<queue, hung, failed, answered>>

\* 上游永不返回（只有 UpstreamSlow 时才可能）
Hang ==
  /\ UpstreamSlow
  /\ \E r \in inFlight \ hung :
       /\ hung' = hung \cup {r}
       /\ UNCHANGED <<queue, inFlight, served, failed, answered>>

\* 代理自己超时：worker 释放。若客户端此前已拿到 504（在 answered 里），
\* 把它从 answered 移到 failed，避免同一个请求被重复计数。
ProxyTimeout ==
  /\ TimeoutEnabled
  /\ \E r \in hung :
       /\ inFlight' = inFlight \ {r}
       /\ hung' = hung \ {r}
       /\ failed' = failed \cup {r}
       /\ answered' = answered \ {r}
       /\ UNCHANGED <<queue, served>>

\* nginx 60s：客户端拿到 504。
\*   - 排队中的请求：直接离开队列（worker 从没被占用）
\*   - 已占 worker 的请求：留在 inFlight，worker 不释放
ClientTimeout ==
  \/ /\ \E r \in queue :
          /\ queue' = queue \ {r}
          /\ answered' = answered \cup {r}
          /\ UNCHANGED <<inFlight, hung, served, failed>>
  \/ /\ \E r \in hung \ answered :
          /\ answered' = answered \cup {r}
          /\ UNCHANGED <<queue, inFlight, hung, served, failed>>

Next == Admit \/ Respond \/ Hang \/ ProxyTimeout \/ ClientTimeout

\* 公平性：只要某步一直可做，它最终会做
Spec == Init /\ [][Next]_vars
        /\ WF_vars(Admit)
        /\ WF_vars(Respond)
        /\ WF_vars(ProxyTimeout)
        /\ WF_vars(ClientTimeout)

Safety == TypeOK

\* 每个请求最终都有结果（成功 / 代理失败 / nginx 504）
AllAnswered == <>(\A r \in Requests : r \in served \/ r \in failed \/ r \in answered)

\* 被占用的 worker 最终释放：这才是上游挂住时的真事故。
\* 必须写成「凡占用过 → 最终不再占用」，不能写成 <>(inFlight = {})：
\* 初始状态 inFlight 就是空的，那样写会在第一步就成立，永远绿（空真）。
WorkerRelease == \A r \in Requests : (r \in inFlight) ~> (r \notin inFlight)

====
