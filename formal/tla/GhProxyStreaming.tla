---- MODULE GhProxyStreaming ----
\* G5 的抽象模型：流式转发下，内存与 fd 有界，不随响应体大小增长。
\*
\* 建模的抽象：
\*   - 每个在途请求最多持有一个 chunk 缓冲；RecvChunk 取到一块、SendChunk 发给下游后释放。
\*     两个动作可以无限重复，但状态里没有累计字节数——body 再长，内存也只受
\*     「在途请求数 × ChunkSize」约束；
\*   - 每个在途请求占一条上游连接（fd），基础 fd（nginx/监听/客户端等）是常量 BaseFds。
\*
\* 两个配置：
\*   streaming.cfg   BadBuffering=FALSE → 所有不变式成立（流式转发的行为）
\*   buffer_all.cfg  BadBuffering=TRUE  → 模拟「把整个 body 读进内存」：mem 会累积，
\*                     Safety 必须被违反（证明这个模型能变红）
\*
\* 说明：TLC 只能穷举有限状态，所以这里不把「826MB」当状态；用「Recv/Send 可任意重复而
\* mem 不累积」表达「不随 body 增长」。真实 RSS / fd 数字由容器 C5 实测（见 ACCEPTANCE.md）。

EXTENDS Naturals, FiniteSets

CONSTANTS
  K,               \* 槽位上限
  Requests,        \* 请求集合
  ChunkSize,       \* 一个 chunk 缓冲占的内存单位
  BaseFds,         \* 基础 fd 数（nginx、监听 socket 等）
  BadBuffering     \* TRUE：模拟整体读入内存（反控用）

VARIABLES
  active,          \* 在途请求
  buffer,          \* 当前持有一个 chunk 缓冲的请求（buffer ⊆ active）
  mem,             \* 内存单位
  fds              \* 打开的 fd 数

vars == <<active, buffer, mem, fds>>

TypeOK ==
  /\ active \subseteq Requests
  /\ buffer \subseteq active
  /\ mem \in Nat
  /\ fds \in Nat
  /\ Cardinality(active) <= K
  /\ mem = Cardinality(buffer) * ChunkSize
  /\ fds = BaseFds + Cardinality(active)

MemBound == mem <= K * ChunkSize
FdBound == fds <= BaseFds + K

Safety == TypeOK /\ MemBound /\ FdBound

Init ==
  /\ active = {}
  /\ buffer = {}
  /\ mem = 0
  /\ fds = BaseFds

Admit ==
  /\ Cardinality(active) < K
  /\ \E r \in Requests \ active :
       /\ active' = active \cup {r}
       /\ fds' = fds + 1
       /\ UNCHANGED <<buffer, mem>>

Finish ==
  /\ \E r \in active \ buffer :
       /\ active' = active \ {r}
       /\ fds' = fds - 1
       /\ UNCHANGED <<buffer, mem>>

\* 取到一块 chunk：只增加一块缓冲，不累计 body 长度
RecvChunk ==
  /\ \E r \in active \ buffer :
       /\ buffer' = buffer \cup {r}
       /\ mem' = mem + ChunkSize
       /\ UNCHANGED <<active, fds>>

\* 把这块发给下游：释放缓冲，内存回到原值
SendChunk ==
  /\ \E r \in buffer :
       /\ buffer' = buffer \ {r}
       /\ mem' = mem - ChunkSize
       /\ UNCHANGED <<active, fds>>

\* 反控：把整个 body 读进内存（mem 只增不减）
Accumulate ==
  /\ BadBuffering
  /\ \E r \in active :
       /\ mem' = mem + ChunkSize
       /\ UNCHANGED <<active, buffer, fds>>

Next == Admit \/ Finish \/ RecvChunk \/ SendChunk \/ Accumulate

Spec == Init /\ [][Next]_vars

====
