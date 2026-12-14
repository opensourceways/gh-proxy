# -*- coding: utf-8 -*-
"""元测试：意图、用例、改坏登记三者必须对得上。

规则说明见 doc/meta_test.md。不联网、不导入被测模块。
"""

# Standard Library
import ast
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DOC_DIR = REPO / "doc"
INTENT_DOC = DOC_DIR / "intents.md"
DESIGN_DOC = DOC_DIR / "test_case_design.md"
SCENARIO_DOC = DOC_DIR / "scenario_model.md"

INTENT_RE = re.compile(r"^## (INT-\d+)\s", re.MULTILINE)
TAG_RE = re.compile(r"^# 意图：(\d+)\n((?:@[^\n]*\n)*)def (test_\w+)\(", re.MULTILINE)
CASE_RE = re.compile(r"(tests/(?:integration/)?test_[a-z0-9_]+\.py)::(test_[a-z0-9_]+)")
SCENARIO_RE = re.compile(r"^\| (S\d+\.\d+) ", re.MULTILINE)
FORBIDDEN_IN_TESTS = {"size_limit", "CHUNK_SIZE"}
HARNESS_FILES = {"test_doc_traceability.py"}
# 明确不挂意图的用例（必须写理由），键是 文件::用例
DECLARED_OFF = {}
WHY_BANNED = ("最佳实践", "为了稳定", "提升质量", "TODO")
INTENT_FIELDS = ("- 在哪：", "- 要保证：", "- 为什么：", "- 来源：", "- 状态：")


def _intent_blocks():
    text = INTENT_DOC.read_text(encoding="utf-8")
    matches = list(INTENT_RE.finditer(text))
    blocks = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        blocks[match.group(1)] = text[match.start():end]
    return blocks


def _tagged_cases():
    """{INT-01: [(file, func, chunk), ...]}，chunk 是标记到 def 之间的原文。"""
    result = {}
    for path in sorted((REPO / "tests").glob("test_*.py")):
        if path.name in HARNESS_FILES:
            continue
        text = path.read_text(encoding="utf-8")
        for match in TAG_RE.finditer(text):
            num = f"INT-{match.group(1)}"
            result.setdefault(num, []).append((path.name, match.group(3), match.group(2)))
    return result


def _defined_tests(path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return {n.name for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")}


# ---------------------------------------------------------------- 意图侧

def test_intents_are_parsed():
    blocks = _intent_blocks()
    assert len(blocks) >= 10, f"只解析到 {len(blocks)} 条意图，检查标题格式"


def test_every_intent_is_complete():
    missing = {}
    for name, body in _intent_blocks().items():
        absent = [f.strip("- ：") for f in INTENT_FIELDS if f not in body]
        if absent:
            missing[name] = absent
    assert not missing, f"意图缺字段：{missing}"


def test_every_passing_intent_has_a_test():
    tagged = _tagged_cases()
    missing = [name for name, body in _intent_blocks().items()
               if "- 状态：通过" in body and name not in tagged]
    assert not missing, f"标「通过」但没有用例：{missing}"


def test_unfixed_or_pending_intent_has_no_test():
    tagged = _tagged_cases()
    offenders = [f"{name}（{body.split('- 状态：')[1].strip()[:2]}）"
                 for name, body in _intent_blocks().items()
                 if "- 状态：待补" in body or "- 状态：未修" in body
                 for _ in [0] if name in tagged]
    assert not offenders, f"未修/待补的意图不该有用例：{offenders}"


def test_intent_references_exist():
    blocks = _intent_blocks()
    ghosts = [name for name in _tagged_cases() if name not in blocks]
    assert not ghosts, f"用例标了不存在的意图：{ghosts}"


def test_every_test_file_is_accounted_for():
    files = {p.name for p in (REPO / "tests").glob("test_*.py")}
    tagged_files = {case[0] for cases in _tagged_cases().values() for case in cases}
    orphans = sorted(files - tagged_files - HARNESS_FILES)
    assert not orphans, f"这些测试文件既没标意图也不在豁免表：{orphans}"


def test_intent_tests_are_not_skipped():
    offenders = [f"{name}::{func}" for name, cases in _tagged_cases().items()
                 for _, func, between in cases if "skip" in between or "xfail" in between]
    assert not offenders, f"标了意图的用例不许 skip/xfail：{offenders}"


# ---------------------------------------------------------------- 用例侧

def test_referenced_cases_exist():
    missing = []
    for module_file, func in set(CASE_RE.findall(DESIGN_DOC.read_text(encoding="utf-8"))):
        path = REPO / module_file
        if not path.exists() or func not in _defined_tests(path):
            missing.append(f"{module_file}::{func}")
    assert not missing, "文档引用了不存在的用例: " + ", ".join(missing)


def test_every_scenario_is_in_design_matrix():
    scenarios = set(SCENARIO_RE.findall(SCENARIO_DOC.read_text(encoding="utf-8")))
    design = DESIGN_DOC.read_text(encoding="utf-8")
    missing = sorted(s for s in scenarios if s not in design)
    assert not missing, f"这些场景没有用例: {missing}"


def test_tests_do_not_use_subject_constants():
    offenders = []
    for path in sorted((REPO / "tests").glob("test_*.py")):
        if path.name in HARNESS_FILES:
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for name in FORBIDDEN_IN_TESTS:
                if re.search(r"\b" + re.escape(name) + r"\b", line) and "monkeypatch" not in line:
                    offenders.append(f"{path.name}:{lineno} {name}")
    assert not offenders, "期望值不能用被测常量: " + ", ".join(offenders)


# ---------------------------------------------------------------- 改坏登记

def test_registered_mutations_still_apply():
    import sys
    sys.path.insert(0, str(REPO / "tests"))
    from mutation_registry import ROWS

    source = (REPO / "app" / "main.py").read_text(encoding="utf-8")
    bad = [f"{row['intent']}: find 出现 {source.count(row['find'])} 次"
           for row in ROWS if source.count(row["find"]) != 1]
    assert not bad, "改坏行已失效（find 必须恰好出现一次）: " + ", ".join(bad)


def test_mutation_rows_match_their_intent():
    import sys
    sys.path.insert(0, str(REPO / "tests"))
    from mutation_registry import ROWS

    intents = INTENT_DOC.read_text(encoding="utf-8")
    problems = []
    for row in ROWS:
        if row["intent"] not in _intent_blocks():
            problems.append(f"{row['intent']} 不存在")
        if row["clause"] not in intents:
            problems.append(f"{row['intent']} 的 clause 不是意图原文")
        file_part, _, func = row["must_fail"].partition("::")
        path = REPO / file_part
        if not path.exists() or func not in _defined_tests(path):
            problems.append(f"{row['intent']} 的用例不存在：{row['must_fail']}")
    assert not problems, "改坏登记与意图/用例不一致: " + ", ".join(problems)


# ---------------------------------------------------------------- 补充检查

def test_every_intent_explains_why():
    """「为什么」要写出不保证的后果，不能写口号。"""
    problems = {}
    for name, body in _intent_blocks().items():
        why = next((l for l in body.splitlines() if l.startswith("- 为什么：")), "")
        text = why.split("：", 1)[-1].strip()
        if len(text) < 15:
            problems[name] = "为什么太短"
        elif any(word in text for word in WHY_BANNED):
            problems[name] = f"为什么是口号：{text}"
    assert not problems, f"意图的「为什么」没写后果：{problems}"


def test_every_test_is_tagged_or_declared_off():
    """逐条登记：每个 def test_ 要么标了意图，要么在 DECLARED_OFF 里写明理由。

    只查文件级不够——在已标意图的文件里新增一条没标的用例，原来会漏过去。
    """
    tagged = {func for cases in _tagged_cases().values() for _, func, _ in cases}
    problems = []
    for path in sorted((REPO / "tests").glob("test_*.py")):
        if path.name in HARNESS_FILES:
            continue
        for func in _defined_tests(path):
            if func in tagged:
                continue
            if f"{path.name}::{func}" not in DECLARED_OFF:
                problems.append(f"{path.name}::{func}")
    assert not problems, "这些用例既没标意图也没登记豁免：" + ", ".join(problems)


def test_registered_rows_declare_layer_gap():
    """登记行要么有单元层用例（unit），要么写 why_no_unit 说明为什么没有。"""
    import sys
    sys.path.insert(0, str(REPO / "tests"))
    from mutation_registry import ROWS

    problems = []
    for row in ROWS:
        if row.get("unit"):
            path_part, _, func = row["unit"].partition("::")
            if not (REPO / path_part).exists() or func not in _defined_tests(REPO / path_part):
                problems.append(f"{row['intent']}: unit 用例不存在")
        elif not row.get("why_no_unit", "").strip():
            problems.append(f"{row['intent']}: 缺 why_no_unit")
    assert not problems, "登记行的层缺失没说明：" + ", ".join(problems)


def test_ci_workflow_runs_the_harness():
    """CI 接线本身也要有守卫：workflow 里少跑一个脚本，测试全绿也等于没门禁。"""
    workflow = (REPO / ".github" / "workflows" / "test.yaml").read_text(encoding="utf-8")
    required = (
        "pytest tests",
        "scripts/mutation_check.py",
        "scripts/intent_matrix.py --check",
        "tests/test_online.py",
        "scripts/formal_check.py",
        "scripts/container_check.py",
    )
    missing = [step for step in required if step not in workflow]
    assert not missing, f"CI workflow 没有跑这些步骤：{missing}"
    assert "pull_request" in workflow, "workflow 必须在 pull_request 上触发，否则 PR 不受门禁约束"
