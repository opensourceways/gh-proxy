# -*- coding: utf-8 -*-
"""元测试：文档里的用例必须真实存在，且不许用被测常量拼期望值。

对应 doc/meta_test.md 的 M1 / M2。不联网、不导入被测模块。
"""

# Standard Library
import ast
import re
from pathlib import Path

DOC_DIR = Path(__file__).resolve().parents[1] / "doc"
DESIGN_DOC = DOC_DIR / "test_case_design.md"
SCENARIO_DOC = DOC_DIR / "scenario_model.md"

CASE_RE = re.compile(r"(tests/(?:integration/)?test_[a-z0-9_]+\.py)::(test_[a-z0-9_]+)")
SCENARIO_RE = re.compile(r"^\| (S\d+\.\d+) ", re.MULTILINE)

# M2：被测模块里控制行为、又被用例直接当期望值的常量
FORBIDDEN_IN_TESTS = {"size_limit", "CHUNK_SIZE"}


def _referenced_cases():
    text = DESIGN_DOC.read_text(encoding="utf-8")
    return sorted(set(CASE_RE.findall(text)))


def _defined_tests(path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
    }


def test_design_doc_lists_cases():
    cases = _referenced_cases()

    assert len(cases) >= 20, f"用例矩阵只解析到 {len(cases)} 条，检查表格格式"


def test_referenced_cases_exist():
    """M1：矩阵里写的文件与函数必须存在。"""
    missing = []
    for module_file, func in _referenced_cases():
        path = Path(__file__).resolve().parents[1] / module_file
        if not path.exists():
            missing.append(f"{module_file} 不存在")
            continue
        if func not in _defined_tests(path):
            missing.append(f"{module_file}::{func}")
    assert not missing, "文档引用了不存在的用例: " + ", ".join(missing)


def test_every_scenario_is_in_design_matrix():
    """M1：场景模型里的 S 编号必须都在矩阵里出现。"""
    scenarios = set(SCENARIO_RE.findall(SCENARIO_DOC.read_text(encoding="utf-8")))
    design = DESIGN_DOC.read_text(encoding="utf-8")

    missing = sorted(s for s in scenarios if s not in design)
    assert not missing, f"这些场景没有用例: {missing}"


def test_tests_do_not_use_subject_constants():
    """M2：期望值不能用被测常量拼出来。"""
    offenders = []
    for path in sorted((Path(__file__).resolve().parents[1] / "tests").glob("test_*.py")):
        if path.name == "test_doc_traceability.py":
            # 本文件自己声明了常量清单，不参与扫描
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for name in FORBIDDEN_IN_TESTS:
                if re.search(r"\b" + re.escape(name) + r"\b", line) and "monkeypatch" not in line:
                    offenders.append(f"{path.name}:{lineno} {name}")
    assert not offenders, "期望值不能用被测常量: " + ", ".join(offenders)


# ------------------------------------------------------------ M7 / M8

REGRESSION_DOC = DOC_DIR / "regression_scenarios.md"
REG_RE = re.compile(r"^## (REG-[GP]\d+)\b", re.MULTILINE)
OBJECTIVE_FIELDS = ("触发条件：", "后果：", "不测的风险：")


def _regression_blocks():
    text = REGRESSION_DOC.read_text(encoding="utf-8")
    matches = list(REG_RE.finditer(text))
    blocks = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        blocks[match.group(1)] = text[match.start():end]
    return blocks


def test_every_regression_has_objective():
    """M7：每条 REG 必须有 Why 三行——触发条件 / 后果 / 不测的风险。"""
    missing = {}
    for reg, body in _regression_blocks().items():
        if "- Why：" not in body:
            missing[reg] = "缺少 Why 段"
            continue
        absent = [f for f in OBJECTIVE_FIELDS if f not in body]
        if absent:
            missing[reg] = "缺少 " + "、".join(absent)
    assert not missing, f"M7 未写测试目标：{missing}"


def test_pending_regressions_are_marked_as_such():
    """M8：未修的缺陷（REG-P*）用例必须写“待补”，已闭环（REG-G*）不许写待补。"""
    offenders = []
    for reg, body in _regression_blocks().items():
        has_case = "- 用例：" in body
        pending = "待补" in body
        if not has_case:
            offenders.append(f"{reg} 没有 用例 行")
        elif reg.startswith("REG-P") and not pending:
            offenders.append(f"{reg} 是未修缺陷，用例应写“待补”")
        elif reg.startswith("REG-G") and pending:
            offenders.append(f"{reg} 已闭环，不该是“待补”")
    assert not offenders, "REG 状态与用例不一致: " + ", ".join(offenders)
