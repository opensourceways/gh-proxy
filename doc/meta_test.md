# 元测试规则（META-TEST）

**元测试 = 测这套测试本身**，不是测 gh-proxy 行为。它回答一个问题：
**什么样的用例才算有效？** 一句话：从对外入口进入的行为用例，声明它锁的性质，
并且把代码按那条性质改坏之后，它会变红。

```
性质（用例上方 `# 性质：P-<意图号>.<序号> <一句话>`）
  └─ 用例（tests/）
        └─ 改坏验证（tests/mutation_registry.py，一行 = 一条性质 + 一次改坏）
意图台账（doc/intents.md）：要保证什么、为什么、来源、状态；性质编号用意图号回指
```

有模型的性质（现在 5 条）另在 `doc/specs.md` 写四段：条件 / 假设 / 界限 / 结论。
单点性质只写用例上方那一行，不写四段。

旧版的 CAP/SC 分层已删除，能力地图并入 `doc/formal_verification_design.md` §2.7。
工作流入口、每个门禁的判定与「红了回哪一步」见同一文档的 §2.6。

## 怎么保证性质和用例对得上

| 关 | 谁在做 | 能抓到什么 | 抓不到什么 |
|---|---|---|---|
| ① 标签 | 用例上方 `# 性质：P-xx.x 一句话` | 这条用例**声称**锁哪条性质 | 声称得对不对 |
| ② 结构机检 | `tests/test_doc_traceability.py`（16 条），CI 跑 | 编号、字段、标签、登记表自洽 | 用例是不是真的测到了那句话 |
| ③ 改坏 | `scripts/mutation_check.py`（10 行），CI 跑 | 改坏后用例确实红；不改坏时必须绿 | 改坏范围是否恰当 |
| ④ 语义评审 | 人读代码与性质原文，**不进 CI** | 拆句、边界取值、是否从入口测 | 自动化不了 |

## ② 的 16 条检查

| 检查 | 抓什么 | 什么情况会红 |
|---|---|---|
| `test_intents_are_parsed` | 意图标题能解析出编号，且不少于 10 条 | 标题格式改坏，检查整体空转 |
| `test_every_intent_is_complete` | 在哪/要保证/为什么/来源/状态 五栏都在 | 新意图漏了「来源」 |
| `test_every_intent_explains_why` | 「为什么」要写出不保证的后果（≥15 字，且不含“最佳实践/为了稳定/提升质量”） | 写成口号，读不出风险 |
| `test_properties_are_parsed` | 用例上方的性质声明能解析，且不少于 10 条 | 标签格式改坏，检查整体空转 |
| `test_property_ids_point_to_real_intents` | 性质编号里的意图号真实存在 | 写了 `P-99.1` |
| `test_property_sentences_are_consistent` | 同一条性质在多处声明时，一句话必须一致 | 两条用例对同一性质写了不同说法 |
| `test_every_passing_intent_has_a_property_case` | 标「通过」的意图至少有一条用例挂到 `P-<号>.*` | 标了通过但没人锁 |
| `test_unfixed_or_pending_intent_has_no_property_case` | 标「待补」「未修」的不许有 `P-<号>.*` 用例 | 功能没做先用例标上去 |
| `test_every_test_file_is_accounted_for` | 每个测试文件要么标性质，要么在豁免表 | 新加 `test_x.py` 没标也没解释 |
| `test_every_test_is_tagged_or_declared_off` | **逐条** `def test_` 要么标性质，要么在 `DECLARED_OFF` 登记理由 | 在已标性质的文件里新增一条没标的用例（只查文件级会漏） |
| `test_property_tests_are_not_skipped` | 标了性质的用例不许 skip/xfail | 用例挂了 `@pytest.mark.skip` |
| `test_tests_do_not_use_subject_constants` | 期望值写字面量，不引用 `size_limit`、`CHUNK_SIZE` | 改默认值测试跟着变，等于没测 |
| `test_registered_mutations_still_apply` | 登记行的 `find` 在源码里恰好出现一次 | 源码重构后改坏静默失效 |
| `test_mutation_rows_match_their_property` | 登记行的性质被某条用例声明；`must_fail` 用例真实存在 | 性质没用例、用例被删或改名 |
| `test_registered_rows_declare_layer_gap` | 登记行要么有 `unit` 用例，要么写 `why_no_unit` | 缺单元层却不说明，误以为入口层已足够 |
| `test_ci_workflow_runs_the_harness` | workflow 必须跑 `pytest tests`、`mutation_check.py`、`intent_matrix.py --check`、`tests/test_online.py`、`formal_check.py`、`container_check.py`，且在 `pull_request` 上触发 | 删掉某个 CI 步骤后测试仍绿，门禁静默失效 |

## 入口层：全部走自起服务

没有“优先”一说：`tests/conftest.py` 的 `client` fixture 本身就是自起服务——
`werkzeug.serving.make_server` 在 127.0.0.1 起 gh-proxy 本体，用例通过真实 socket 打它。
所有用例都走这条路，不存在第二条。

两个必须知道的点：

- 用例 monkeypatch 的是 `ghproxy.requests.request`，而 `ghproxy.requests` 与 `requests`
  是同一个模块对象，补丁会波及自起服务自己的出站请求；conftest 因此保存了
  `_original_request`，自起服务只用它，确保测的是真实 HTTP 而不是被替换掉的假上游。
- 上游仍由假响应顶替：本仓库不联网，也不测任何部署。

## 在线层

`tests/test_online.py`，标 `@pytest.mark.online`：**自起 gh-proxy + 真实上游 github.com**。

- 不打任何部署实例，测的仍是自己；
- 默认不跑：CI 用 `-m 'not integration and not online'` 排除；手动 `pytest tests/test_online.py -q`；
- 对应意图的状态写「在线通过」，`scripts/intent_matrix.py --check` 仍要求它至少有一条用例。

在线层能证明、离线层证明不了的两件事：真实上游的 401/404 语义（谁来定状态码），
以及 GitHub 的 401 文案随 User-Agent/凭据变化（本机 `Invalid username or token...`，
线上部署 `Repository not found.`）——所以断言写“是上游文案”，不写固定句子。

## ③ 改坏验证

```bash
python scripts/mutation_check.py            # 全部行
python scripts/mutation_check.py --only P-04.1
```

对每条登记行：原代码跑 `must_fail` 必须通过；复制 `app/` 到临时目录按
`find` → `replace` 改坏后用改坏版本的 app 再跑同一条用例，必须失败。
`cwd` 必须是改坏目录——`python -m pytest` 把 cwd 放在 `sys.path[0]`，
否则 `import app` 仍解析到仓库里未改坏的那份。

## ④ 语义评审（人不进 CI）

自动化抓不到的四类问题，只能读性质原文与代码路径判断：

1. 一条性质把两件事并成一句；
2. 边界取值没贴边界（比如只测了超限，没测刚好等于上限）；
3. 用例绕过入口、直接调内部函数；
4. 改坏恰好只违反这一条，还是顺手违反了别的。

## 不对应性质的测试

`tests/test_doc_traceability.py` 是元测试本身，不需要性质。新增此类文件必须在这里登记理由。

## CI 里跑什么

`.github/workflows/test.yaml` 四个 job，任何一步红都算红：

| job | 命令 |
|---|---|
| `pytest` | `pytest tests -q -m 'not integration and not online'`、`python scripts/mutation_check.py`、`python scripts/intent_matrix.py --check` |
| `formal` | `python scripts/formal_check.py`（退出码 0 / 1 / 2 / 3 / 4，见设计 §2.6） |
| `container` | `docker build` + `python scripts/container_check.py --image gh-proxy:ci` |
| `online` | `pytest tests/test_online.py -q`（只在 PR 与手动触发时跑） |

入口层用例走 `tests/conftest.py` 的自起服务（真实 socket），上游由假响应替换，不联网；
`container` job 另外起真实 nginx + uWSGI，验证部署侧行为。
