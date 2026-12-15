---- MODULE GhProxyAsync ----
\* ASGI 版（`app/asgi.py`）的占用模型：请求排队 → 占槽位 → 上游（可能挂住）→ 结束。
\*
\* 与同步版模型（GhProxyWorkers）的区别：
\*   - 同步版的上限是 worker 数（进程独占，一个 worker 一次一个请求）；
\*   - 异步版没有 worker 概念，上限是**显式槽位** K（GH_PROXY_MAX_INFLIGHT），
\*     一个协程占一个槽位，挂起时不占线程。
\*
\* 要检查的三件事：
\*   CapInvariant   同时在途的请求数不超过 K（安全性质）
\*   AllAnswered    每个请求最终都有结果（成功 / 代理失败 / 客户端 504 / 客户端断开）
\*   SlotRelease    占过槽位的请求最终都会归还槽位（活性，这才是「不会把服务占死」）
\*
\* 三个配置：
\*   async.cfg        K=2，超时开、取消开 → 三条都必须成立（要实现的 ASGI 行为）
\*   stuck.cfg        K=2，超时关、取消关 → AllAnswered 仍成立（nginx 60s 会给 504），
\*                    但 SlotRelease 必须被违反
\*   nocap.cfg        CapEnabled=FALSE（不设上限）→ CapInvariant 变成恒真，
\*                    用来确认「这条不变式只有在开了上限时才有内容」
\*
\* 第二个配置跑不出 SlotRelease 违反，说明模型没在检查泄漏，按红处理。

EXTENDS Naturals, FiniteSets

CONSTANTS
  K,               \* 槽位上限（GH_PROXY_MAX_INFLIGHT）
  Requests,        \* 请求集合
  CapEnabled,      \* 是否设上限
  TimeoutEnabled,  \* 回源是否有超时
  CancelEnabled,   \* 客户端断开是否取消上游并归还槽位
  UpstreamSlow     \* 上游是否可能永不响应

VARIABLES
  queue,           \* 等待槽位的请求
  active,          \* 占着槽位的请求
  hung,            \* 占着槽位且上游永不回（active 的子集）
  served,          \* 成功
  failed,          \* 代理自己判失败（500/502），槽位已归还
  answered,        \* 客户端拿到 504（nginx 60s），槽位可能仍被占
  dropped          \* 客户端断开：请求消失，槽位归还

vars == <<queue, active, hung, served, failed, answered, dropped>>

TypeOK ==
  /\ queue \subseteq Requests
  /\ active \subseteq Requests
  /\ hung \subseteq active
  /\ served \subseteq Requests
  /\ failed \subseteq Requests
  /\ answered \subseteq Requests
  /\ dropped \subseteq Requests
  /\ queue \cap active = {}
  /\ served \cap failed = {}
  /\ served \cap answered = {}
  /\ failed \cap answered = {}
  /\ served \cap dropped = {}
  /\ failed \cap dropped = {}
  /\ answered \cap dropped = {}
  /\ (CapEnabled => Cardinality(active) <= K)          \* 安全性质：不超过槽位上限
  /\ (queue \cup active \cup served \cup failed \cup answered \cup dropped) = Requests
  /\ Cardinality(served) + Cardinality(failed) + Cardinality(dropped)
     + Cardinality(answered \ active)
     + Cardinality(queue) + Cardinality(active) = Cardinality(Requests)

Init ==
  /\ queue = Requests
  /\ active = {}
  /\ hung = {}
  /\ served = {}
  /\ failed = {}
  /\ answered = {}
  /\ dropped = {}

\* 有空槽位就接一个请求
Admit ==
  /\ queue # {}
  /\ (CapEnabled => Cardinality(active) < K)
  /\ \E r \in queue :
       /\ queue' = queue \ {r}
       /\ active' = active \cup {r}
       /\ UNCHANGED <<hung, served, failed, answered, dropped>>

\* 上游返回，槽位归还
Respond ==
  /\ \E r \in active \ hung :
       /\ active' = active \ {r}
       /\ served' = served \cup {r}
       /\ UNCHANGED <<queue, hung, failed, answered, dropped>>

\* 上游永不返回
Hang ==
  /\ UpstreamSlow
  /\ \E r \in active \ hung :
       /\ hung' = hung \cup {r}
       /\ UNCHANGED <<queue, active, served, failed, answered, dropped>>

\* 代理超时：槽位归还
ProxyTimeout ==
  /\ TimeoutEnabled
  /\ \E r \in hung :
       /\ active' = active \ {r}
       /\ hung' = hung \ {r}
       /\ failed' = failed \cup {r}
       /\ answered' = answered \ {r}
       /\ UNCHANGED <<queue, served, dropped>>

\* nginx 60s：客户端拿到 504。排队中的离开队列；已占槽位的留在 active
ClientTimeout ==
  \/ /\ \E r \in queue :
          /\ queue' = queue \ {r}
          /\ answered' = answered \cup {r}
          /\ UNCHANGED <<active, hung, served, failed, dropped>>
  \/ /\ \E r \in hung \ answered :
          /\ answered' = answered \cup {r}
          /\ UNCHANGED <<queue, active, hung, served, failed, dropped>>

\* 客户端断开：取消上游，槽位归还（ASGI 能做的，同步模型做不到）
ClientGone ==
  /\ CancelEnabled
  /\ \E r \in active \cup queue :
       /\ queue' = queue \ {r}
       /\ active' = active \ {r}
       /\ hung' = hung \ {r}
       /\ answered' = answered \ {r}
       /\ dropped' = dropped \cup {r}
       /\ UNCHANGED <<served, failed>>

Next == Admit \/ Respond \/ Hang \/ ProxyTimeout \/ ClientTimeout \/ ClientGone

Spec == Init /\ [][Next]_vars
        /\ WF_vars(Admit)
        /\ WF_vars(Respond)
        /\ WF_vars(ProxyTimeout)
        /\ WF_vars(ClientTimeout)

Safety == TypeOK

\* 安全性质：同时在途不超过槽位上限
CapInvariant == CapEnabled => Cardinality(active) <= K

\* 每个请求最终都有结果（成功 / 代理失败 / nginx 504 / 客户端断开）
AllAnswered == \A r \in Requests :
                 (r \in active \/ r \in queue)
                 ~> (r \in served \/ r \in failed \/ r \in answered \/ r \in dropped)

\* 活性：占过槽位的请求最终都会归还槽位（不会把服务占死）
SlotRelease == \A r \in Requests : (r \in active) ~> (r \notin active)

====
