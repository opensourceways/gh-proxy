# 元测试规则（META-TEST）

**元测试 = 测这套测试本身**，不是测 gh-proxy 行为。它回答一个问题：
**什么样的用例才算有效？** 一句话：从对外入口进入的行为用例，声明它锁的性质，
并且把代码按那条性质改坏之后，它会变红。

```
性质（用例上方 `# 性质：S1-01 <一句话>`）
  └─ 用例（tests/，Flask 兼容层 + ASGI 生产入口各一套）
        └─ 改坏验证（tests/mutation_registry.py，一行 = 一条性质 + 一次改坏）
```

被形式化建模的性质（S3-01…03 容量、S5-01/02 活性；G5 内存/fd 另有抽象模型）
在 `doc/specs.md` 写四段：条件 / 假设 / 界限 / 断言。单点性质只写用例上方那一行，不写四段。

旧版的 CAP/SC 分层与意图台账已删除；性质清单、判据现状与缺口见 `doc/specs.md`。
工作流入口、每个门禁的判定与「红了回哪一步」见 `doc/formal_verification_design.md` §2.6。

## 怎么保证性质和用例对得上

| 关 | 谁在做 | 能抓到什么 | 抓不到什么 |
|---|---|---|---|
| ① 标签 | 用例上方 `# 性质：S1-01 <一句话>` | 这条用例**声称**锁哪条性质 | 声称得对不对 |
| ② 结构机检 | `tests/test_doc_traceability.py`（13 条），CI 跑 | 编号在 spec 里存在、判据在、一句话一致、登记表自洽 | 用例是不是真的测到了那句话 |
| ③ 改坏 | `scripts/mutation_check.py`（13 行），CI 跑 | 改坏后用例确实红；不改坏时必须绿 | 改坏范围是否恰当 |
| ④ 语义评审 | 人读代码与性质原文，**不进 CI** | 拆句、边界取值、是否从入口测 | 自动化不了 |

## ② 的 13 条检查

| 检查 | 抓什么 | 什么情况会红 |
|---|---|---|
| `test_properties_are_parsed` | 用例上方的性质声明能解析，且不少于 10 条 | 标签格式改坏，检查整体空转 |
| `test_property_tags_exist_in_spec` | 用例上标的性质编号必须在 `doc/specs.md` 里存在 | 写了一个 spec 里没有的编号 |
| `test_every_spec_property_has_a_judgement` | `doc/specs.md` 每条性质至少有一种判据（用例标签 / 形式化模型 / 容器检查） | spec 加了新性质却没有跑它的判据 |
| `test_every_s1_s2_property_has_asgi_case` | S1/S2 的每条性质都有 ASGI 用例；Flask-only 两条显式登记 | 新性质只加 Flask 用例，或 Flask-only 登记漂了 |
| `test_property_sentences_are_consistent` | 同一条性质在用例标签与 `doc/specs.md` 性质表里，一句话必须一致 | 用例标签与 spec 描述漂了，或两条用例写了不同说法 |
| `test_every_test_file_is_accounted_for` | 每个测试文件要么标性质，要么在豁免表 | 新加 `test_x.py` 没标也没解释 |
| `test_every_test_is_tagged_or_declared_off` | **逐条** `def test_` 要么标性质，要么在 `DECLARED_OFF` 登记理由 | 在已标性质的文件里新增一条没标的用例 |
| `test_property_tests_are_not_skipped` | 标了性质的用例不许 skip/xfail | 用例挂了 `@pytest.mark.skip` |
| `test_tests_do_not_use_subject_constants` | 期望值写字面量，不引用 `size_limit`、`CHUNK_SIZE` | 改默认值测试跟着变，等于没测 |
| `test_registered_mutations_still_apply` | 登记行的 `find` 在源码里恰好出现一次 | 源码重构后改坏静默失效 |
| `test_mutation_rows_match_their_property` | 登记行的性质被某条用例声明；`must_fail` 用例真实存在 | 性质没用例、用例被删或改名 |
| `test_registered_rows_declare_layer_gap` | 登记行要么有 `unit` 用例，要么写 `why_no_unit` | 缺单元层却不说明 |
| `test_ci_workflow_runs_the_harness` | workflow 必须跑 `pytest tests`、`mutation_check.py`、`tests/test_online.py`、`tests/test_online_asgi.py`、`formal_check.py`、`tla_check.py`、`container_check.py`，且在 `pull_request` 上触发 | 删掉某个 CI 步骤后测试仍绿 |

## 入口层：两套实现，两种入口

**Flask 兼容层**（`app/main.py`）用 `tests/conftest.py` 的 `client` fixture：
`werkzeug.serving.make_server` 在 127.0.0.1 起服务，用例通过真实 socket 打它。

**ASGI 生产入口**（`app/asgi.py`）用 `httpx.ASGITransport` 直接打 `asgi.app`，
上游由 `httpx.MockTransport` 注入（`asgi.TEST_TRANSPORT`）——不经过网络。
`tests/test_asgi.py`、`tests/test_asgi_semantics.py`、`tests/test_asgi_matrix.py`
覆盖同一批性质；`tests/test_online.py` 另有真实上游的 ASGI 在线用例。

两个必须知道的点：

- Flask 用例 monkeypatch 的是 `ghproxy.requests.request`，而 `ghproxy.requests` 与 `requests`
  是同一个模块对象，补丁会波及自起服务自己的出站请求；conftest 因此保存了
  `_original_request`，自起服务只用它。
- 上游仍由假响应顶替：本仓库不联网，也不测任何部署。
- S1-15/S1-16 属于 Flask 兼容层的 `iter_content`（ASGI 不走这条路径，由 S1-22 的流式转发覆盖）。

## 在线层

`tests/test_online.py`（Flask）与 `tests/test_online_asgi.py`（ASGI），标 `@pytest.mark.online`：
**自起服务 + 真实上游 github.com**，各三条（S1-17/18/19）。

- 不打任何部署实例，测的仍是自己；
- 默认不跑：CI 用 `-m 'not integration and not online'` 排除；手动 `pytest tests/test_online.py tests/test_online_asgi.py -q`。

在线层能证明、离线层证明不了的两件事：真实上游的 401/404 语义（谁来定状态码），
以及 GitHub 的 401 文案随 User-Agent/凭据变化（本机 `Invalid username or token...`，
线上部署 `Repository not found.`）——所以断言写“是上游文案”，不写固定句子。

## ③ 改坏验证

```bash
python scripts/mutation_check.py            # 全部行（13 行）
python scripts/mutation_check.py --only S1-01
```

对每条登记行：原代码跑 `must_fail` 必须通过；复制 `app/` 到临时目录按
`find` → `replace` 改坏后用改坏版本的 app 再跑同一条用例，必须失败。
`cwd` 必须是改坏目录——`python -m pytest` 把 cwd 放在 `sys.path[0]`，
否则 `import app` 仍解析到仓库里未改坏的那份。`file` 省略时改坏 `app/main.py`；
ASGI 的行写 `"file": "app/asgi.py"`。

## ④ 语义评审（人不进 CI）

自动化抓不到的四类问题，只能读性质原文与代码路径判断：

1. 一条性质把两件事并成一句；
2. 边界取值没贴边界（比如只测了超限，没测刚好等于上限）；
3. 用例绕过入口、直接调内部函数；
4. 改坏恰好只违反这一条，还是顺手违反了别的。

## 不对应性质的测试

`tests/test_doc_traceability.py` 是元测试本身，不需要性质。新增此类文件必须在这里登记理由。

## CI 里跑什么

`.github/workflows/test.yaml` 五个 job，任何一步红都算红：

| job | 命令 |
|---|---|
| `pytest` | `pytest tests -q -m 'not integration and not online'`（Flask 兼容层 + ASGI 入口 + 穷举矩阵）、`python scripts/mutation_check.py` |
| `formal` | `python scripts/formal_check.py`（STALE 覆盖 `app/main.py` / `app/asgi.py`；退出码 0 / 1 / 2 / 3 / 4，见设计 §2.6） |
| `tla` | 装 JDK 17 与 `tla2tools.jar` 后跑 `python scripts/tla_check.py`（2 个 TLA 模型、7 份配置，正反都有） |
| `container` | `docker build` + `python scripts/container_check.py --image gh-proxy:ci`（C0/C1/C3/C4/C5/C6/C7） |
| `online` | `pytest tests/test_online.py tests/test_online_asgi.py -q`（只在 PR 与手动触发时跑；Flask + ASGI 各一套） |

`container` job 起真实 nginx + uvicorn + 容器内假上游，验证部署侧行为。
