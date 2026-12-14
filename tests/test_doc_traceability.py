# -*- coding: utf-8 -*-
"""元测试：性质、用例、改坏登记三者必须对得上；意图台账保持自洽。

用例上方写一行或多行 `# 性质：P-<意图号>.<序号> <一句话>`，声明它锁哪条性质。
规则说明见 doc/meta_test.md。不联网、不导入被测模块。
"""

# Standard Library
import ast
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DOC_DIR = REPO / "doc"
INTENT_DOC = DOC_DIR / "intents.md"

INTENT_RE = re.compile(r"^## (INT-\d+)\s", re.MULTILINE)
PROP_TAG_RE = re.compile(
    r"((?:^# 性质：(P-\d+\.\d+)\s+(.+)\n)+)((?:@[^\n]*\n)*)def (test_\w+)\(",
    re.MULTILINE)
PROP_LINE_RE = re.compile(r"^# 性质：(P-\d+\.\d+)\s+(.+)$", re.MULTILINE)
FORBIDDEN_IN_TESTS = {"size_limit", "CHUNK_SIZE"}
HARNESS_FILES = {"test_doc_traceability.py"}
# 明确不挂性质的用例（必须写理由），键是 文件::用例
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
    """{P-04.1: [(文件, 用例, 标记到 def 之间的原文, 一句话), ...]}。"""
    result = {}
    for path in sorted((REPO / "tests").glob("test_*.py")):
        if path.name in HARNESS_FILES:
            continue
        text = path.read_text(encoding="utf-8")
        for match in PROP_TAG_RE.finditer(text):
            for pid, sentence in PROP_LINE_RE.findall(match.group(1)):
                result.setdefault(pid, []).append(
                    (path.name, match.group(5), match.group(4), sentence.strip()))
    return result


def _intent_of(pid):
    """P-04.1 → INT-04；P-DEP.1 → None（部署性质不挂意图）。"""
    head = pid.split(".", 1)[0]
    return None if head == "P-DEP" else f"INT-{head[2:]}"


def _defined_tests(path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return {n.name for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")}


# ---------------------------------------------------------------- 意图台账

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


# ---------------------------------------------------------------- 性质侧

def test_properties_are_parsed():
    tagged = _tagged_cases()
    assert len(tagged) >= 10, f"只解析到 {len(tagged)} 条性质，检查 `# 性质：P-xx.x 一句话` 格式"


def test_property_ids_point_to_real_intents():
    blocks = _intent_blocks()
    ghosts = sorted({pid for pid in _tagged_cases()
                     if _intent_of(pid) is not None and _intent_of(pid) not in blocks})
    assert not ghosts, f"性质编号指向不存在的意图：{ghosts}"


def test_property_sentences_are_consistent():
    """同一条性质在多处声明时，一句话必须一致。"""
    problems = {}
    for pid, cases in _tagged_cases().items():
        sentences = {sentence for _, _, _, sentence in cases}
        if len(sentences) > 1:
            problems[pid] = sorted(sentences)
    assert not problems, f"同一性质声明了不同的一句话：{problems}"


def test_every_passing_intent_has_a_property_case():
    covered = {_intent_of(pid) for pid in _tagged_cases()} - {None}
    missing = [name for name, body in _intent_blocks().items()
               if "- 状态：通过" in body and name not in covered]
    assert not missing, f"标「通过」但没有用例挂到它的性质上：{missing}"


def test_unfixed_or_pending_intent_has_no_property_case():
    covered = {_intent_of(pid) for pid in _tagged_cases()} - {None}
    offenders = [name for name, body in _intent_blocks().items()
                 if ("- 状态：待补" in body or "- 状态：未修" in body) and name in covered]
    assert not offenders, f"未修/待补的意图不该有用例：{offenders}"


# ---------------------------------------------------------------- 用例侧

def test_every_test_file_is_accounted_for():
    files = {p.name for p in (REPO / "tests").glob("test_*.py")}
    tagged_files = {case[0] for cases in _tagged_cases().values() for case in cases}
    orphans = sorted(files - tagged_files - HARNESS_FILES)
    assert not orphans, f"这些测试文件既没标性质也不在豁免表：{orphans}"


def test_every_test_is_tagged_or_declared_off():
    """逐条登记：每个 def test_ 要么标了性质，要么在 DECLARED_OFF 里写明理由。"""
    tagged = {func for cases in _tagged_cases().values() for _, func, _, _ in cases}
    problems = []
    for path in sorted((REPO / "tests").glob("test_*.py")):
        if path.name in HARNESS_FILES:
            continue
        for func in _defined_tests(path):
            if func in tagged:
                continue
            if f"{path.name}::{func}" not in DECLARED_OFF:
                problems.append(f"{path.name}::{func}")
    assert not problems, "这些用例既没标性质也没登记豁免：" + ", ".join(problems)


def test_property_tests_are_not_skipped():
    offenders = [f"{pid}::{func}" for pid, cases in _tagged_cases().items()
                 for _, func, between, _ in cases if "skip" in between or "xfail" in between]
    assert not offenders, f"标了性质的用例不许 skip/xfail：{offenders}"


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

def _rows():
    import sys
    sys.path.insert(0, str(REPO / "tests"))
    from mutation_registry import ROWS
    return ROWS


def test_registered_mutations_still_apply():
    source = (REPO / "app" / "main.py").read_text(encoding="utf-8")
    bad = [f"{row['property']}: find 出现 {source.count(row['find'])} 次"
           for row in _rows() if source.count(row["find"]) != 1]
    assert not bad, "改坏行已失效（find 必须恰好出现一次）: " + ", ".join(bad)


def test_mutation_rows_match_their_property():
    tagged = _tagged_cases()
    problems = []
    for row in _rows():
        if row["property"] not in tagged:
            problems.append(f"{row['property']} 没有用例声明它")
        file_part, _, func = row["must_fail"].partition("::")
        path = REPO / file_part
        if not path.exists() or func not in _defined_tests(path):
            problems.append(f"{row['property']} 的用例不存在：{row['must_fail']}")
    assert not problems, "改坏登记与性质/用例不一致: " + ", ".join(problems)


def test_registered_rows_declare_layer_gap():
    """登记行要么有单元层用例（unit），要么写 why_no_unit 说明为什么没有。"""
    problems = []
    for row in _rows():
        if row.get("unit"):
            path_part, _, func = row["unit"].partition("::")
            if not (REPO / path_part).exists() or func not in _defined_tests(REPO / path_part):
                problems.append(f"{row['property']}: unit 用例不存在")
        elif not row.get("why_no_unit", "").strip():
            problems.append(f"{row['property']}: 缺 why_no_unit")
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
