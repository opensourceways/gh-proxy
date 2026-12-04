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
