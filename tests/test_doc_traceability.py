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

PROP_TAG_RE = re.compile(
    r"((?:^[ \t]*# 性质：(S\d-\d+)\s+(.+)\n)+)((?:[ \t]*@[^\n]*\n)*)[ \t]*def (test_\w+)\(",
    re.MULTILINE)
PROP_LINE_RE = re.compile(r"^[ \t]*# 性质：(S\d-\d+)\s+(.+)$", re.MULTILINE)
FORBIDDEN_IN_TESTS = {"size_limit", "CHUNK_SIZE"}
HARNESS_FILES = {"test_doc_traceability.py"}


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


# 明确不挂性质的用例（必须写理由），键是 文件::用例。
# test_observability.py 里锁 S6 三条性质的用例已在用例上方标性质；下面只登记
# 辅助用例：它们覆盖的是性质背后的内部细节（_collect_phases 的算术、_TimedAdapter
# 把 SSLContext 交给 urllib3、握手打点、本地真实连接的计时、钩子失效的降级），
# 不对应性质清单里的任何一句，不单独挂编号，CI 里照常跑。
# 新增的观测性用例要么标 `# 性质：S6-xx`，要么加进这个集合并写明理由。
_OBSERVABILITY_AUXILIARY = {
    "test_collect_phases_subtracts_connect_and_handshake",
    "test_collect_phases_without_handshake_marks_is_all_ttfb",
    "test_four_phases_when_handshake_marks_exist",
    "test_timed_adapter_hands_ssl_context_to_urllib3",
    "test_wrap_socket_records_handshake_and_passes_through",
    "test_failed_handshake_leaves_no_end_mark",
    "test_connect_and_ttfb_against_local_server",
    "test_connect_refused_is_classified_as_connect",
    "test_https_upstream_handshake_marks_flow_through_urllib3",
    "test_bad_certificate_is_classified_as_tls",
    "test_working_hooks_are_confirmed_once",
    "test_hook_loss_degrades_phases_and_warns_once",
    "test_http_upstream_and_proxies_do_not_trigger_self_check",
    "test_self_check_error_counts_as_inactive",
    "test_timing_adapter_failure_keeps_default_session",
}
DECLARED_OFF = {
    f"test_observability.py::{name}":
        "观测性辅助用例：只覆盖 S6 性质背后的内部细节（阶段算术 / 适配器装配），不单独挂编号"
    for name in _defined_tests(REPO / "tests" / "test_observability.py")
    if name in _OBSERVABILITY_AUXILIARY
}


def _rows():
    import sys
    sys.path.insert(0, str(REPO / "tests"))
    from mutation_registry import ROWS
    return ROWS


# ---------------------------------------------------------------- 性质侧

def test_properties_are_parsed():
    tagged = _tagged_cases()
    assert len(tagged) >= 10, f"只解析到 {len(tagged)} 条性质，检查 `# 性质：S1-01 一句话` 格式"


def test_property_sentences_are_consistent():
    """同一条性质在多处声明时，一句话必须一致。"""
    problems = {}
    for pid, cases in _tagged_cases().items():
        sentences = {sentence for _, _, _, sentence in cases}
        if len(sentences) > 1:
            problems[pid] = sorted(sentences)
    assert not problems, f"同一性质声明了不同的一句话：{problems}"


# ---------------------------------------------------------------- 用例侧

def test_every_test_file_is_accounted_for():
    files = {p.name for p in (REPO / "tests").glob("test_*.py")}
    tagged_files = {case[0] for cases in _tagged_cases().values() for case in cases}
    declared_off_files = {key.partition("::")[0] for key in DECLARED_OFF}
    orphans = sorted(files - tagged_files - declared_off_files - HARNESS_FILES)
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
        file_part, func = row["must_fail"].split("::")[0], row["must_fail"].split("::")[-1]
        path = REPO / file_part
        if not path.exists() or func not in _defined_tests(path):
            problems.append(f"{row['property']} 的用例不存在：{row['must_fail']}")
    assert not problems, "改坏登记与性质/用例不一致: " + ", ".join(problems)


def test_registered_rows_declare_layer_gap():
    """登记行要么有单元层用例（unit），要么写 why_no_unit 说明为什么没有。"""
    problems = []
    for row in _rows():
        if row.get("unit"):
            path_part, func = row["unit"].split("::")[0], row["unit"].split("::")[-1]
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
        "scripts/formal_check.py",
        "scripts/tla_check.py",
        "scripts/container_check.py",
    )
    missing = [step for step in required if step not in workflow]
    assert not missing, f"CI workflow 没有跑这些步骤：{missing}"
    assert "pull_request" in workflow, "workflow 必须在 pull_request 上触发，否则 PR 不受门禁约束"
