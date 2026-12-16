# -*- coding: utf-8 -*-
"""元测试：性质、用例、改坏登记三者必须对得上。

用例上方写一行或多行 `# 性质：S1-01 <一句话>`，声明它锁哪条性质。
规则说明见 doc/meta_test.md。不联网、不导入被测模块。
"""

# Standard Library
import ast
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SPECS_DOC = REPO / "doc" / "specs.md"

PROP_TAG_RE = re.compile(
    r"((?:^# 性质：(S\d-\d+)\s+(.+)\n)+)((?:@[^\n]*\n)*)def (test_\w+)\(",
    re.MULTILINE)
PROP_LINE_RE = re.compile(r"^# 性质：(S\d-\d+)\s+(.+)$", re.MULTILINE)
FORBIDDEN_IN_TESTS = {"size_limit", "CHUNK_SIZE"}
HARNESS_FILES = {"test_doc_traceability.py"}
# 明确不挂性质的用例（必须写理由），键是 文件::用例
DECLARED_OFF = {}
# 只属于 Flask 兼容层（app/main.py 的 iter_content）的性质；ASGI 由 S1-22 覆盖流式转发
FLASK_ONLY_PROPERTIES = {"S1-15", "S1-16"}


def _tagged_cases():
    """{S1-01: [(文件, 用例, 标记到 def 之间的原文, 一句话), ...]}。"""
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


def _defined_tests(path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return {n.name for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")}


def _spec_properties():
    """{S1-01: [性质描述, 判据, ...]}，解析 doc/specs.md 里的性质表行。"""
    text = SPECS_DOC.read_text(encoding="utf-8")
    rows = {}
    for match in re.finditer(r"^\|\s*(S\d-\d+)\s*\|(.+)$", text, re.MULTILINE):
        rows[match.group(1)] = [cell.strip() for cell in match.group(2).split("|")]
    return rows


def _rows():
    import sys
    sys.path.insert(0, str(REPO / "tests"))
    from mutation_registry import ROWS
    return ROWS


# ---------------------------------------------------------------- 性质侧

def test_properties_are_parsed():
    tagged = _tagged_cases()
    assert len(tagged) >= 10, f"只解析到 {len(tagged)} 条性质，检查 `# 性质：S1-01 一句话` 格式"


def test_property_tags_exist_in_spec():
    """用例上标的性质编号必须在 doc/specs.md 的性质表里存在。"""
    spec_props = _spec_properties()
    ghosts = sorted(set(_tagged_cases()) - set(spec_props))
    assert not ghosts, f"这些性质编号在 doc/specs.md 里不存在：{ghosts}"


def test_every_spec_property_has_a_judgement():
    """doc/specs.md 的每条性质必须有判据：用例标签 / 形式化模型 / 容器检查。"""
    import sys
    spec_props = _spec_properties()
    assert len(spec_props) >= 10, f"只解析到 {len(spec_props)} 条性质行，检查 doc/specs.md 格式"
    missing_judge = [pid for pid, cells in spec_props.items() if len(cells) < 2 or not cells[1]]
    assert not missing_judge, f"这些性质在 spec 表里没写判据：{missing_judge}"

    sys.path.insert(0, str(REPO))
    from formal import spec as formal_spec
    sys.path.insert(0, str(REPO / "scripts"))
    import container_check

    judged = set(_tagged_cases()) | set(formal_spec.PROPERTIES)
    judged |= set(getattr(container_check, "CONTAINER_PROPERTIES", ()))
    unjudged = sorted(set(spec_props) - judged)
    assert not unjudged, f"这些性质在 spec 里列了，却没有用例/模型/容器检查：{unjudged}"


def test_every_s1_s2_property_has_asgi_case():
    """S1/S2 的每条性质都要有 ASGI 用例；Flask-only 的两条显式登记。"""
    spec_props = _spec_properties()
    asgi_covered = set()
    for path in sorted((REPO / "tests").glob("test_*.py")):
        if "asgi" not in path.name.lower():
            continue
        text = path.read_text(encoding="utf-8")
        asgi_covered |= set(re.findall(r"^# 性质：(S\d-\d+)", text, re.MULTILINE))
    missing = sorted(
        pid for pid in spec_props
        if pid.startswith(("S1-", "S2-"))
        and pid not in FLASK_ONLY_PROPERTIES
        and pid not in asgi_covered
    )
    assert not missing, f"这些 S1/S2 性质没有 ASGI 用例：{missing}"
    leaked = sorted(FLASK_ONLY_PROPERTIES & asgi_covered)
    assert not leaked, f"这些性质已登记为 Flask-only，却出现在 ASGI 用例里：{leaked}"


def test_property_sentences_are_consistent():
    """同一条性质在用例标签与 doc/specs.md 性质表里，一句话必须一致。"""
    spec_props = _spec_properties()
    problems = {}
    for pid, cases in _tagged_cases().items():
        sentences = {sentence for _, _, _, sentence in cases}
        if pid in spec_props:
            sentences.add(spec_props[pid][0])
        if len(sentences) > 1:
            problems[pid] = sorted(sentences)
    assert not problems, f"同一性质声明了不同的一句话：{problems}"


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

def test_registered_mutations_still_apply():
    sources = {}
    bad = []
    for row in _rows():
        target = row.get("file", "app/main.py")
        if target not in sources:
            sources[target] = (REPO / target).read_text(encoding="utf-8")
        hits = sources[target].count(row["find"])
        if hits != 1:
            bad.append(f"{row['property']}（{target}）: find 出现 {hits} 次")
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
        "tests/test_online.py",
        "tests/test_online_asgi.py",
        "scripts/formal_check.py",
        "scripts/tla_check.py",
        "scripts/container_check.py",
    )
    missing = [step for step in required if step not in workflow]
    assert not missing, f"CI workflow 没有跑这些步骤：{missing}"
    assert "pull_request" in workflow, "workflow 必须在 pull_request 上触发，否则 PR 不受门禁约束"
