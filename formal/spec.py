# -*- coding: utf-8 -*-
"""规约读取与 STALE 比对。

规约是声明式输入（`doc/specs.md`）：被建模文件 + blob + 性质编号。
本模块只做「读」与「比对」，不跑模型、不打印结论。
"""

# Standard Library
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SPECS = REPO / "doc" / "specs.md"

# 模型实现的性质编号；顺序必须与规约里 `## P-xx.x` 的出现顺序一致
PROPERTIES = ("P-04.1", "P-04.2", "P-09.1", "P-09.2", "P-12.1",
              "P-DEP.1", "P-DEP.2", "P-DEP.3")


class SpecError(Exception):
    """规约与模型对不上（入口按 config-error 退出 4）。"""


def read_spec():
    """返回 (被建模文件, 规约记录的 blob)。"""
    text = SPECS.read_text(encoding="utf-8")
    modeled = re.search(r"^- 被建模文件：`([^`]+)`", text, re.MULTILINE)
    blob = re.search(r"^- blob：`([0-9a-f]{40})`", text, re.MULTILINE)
    declared = tuple(re.findall(r"^## (P-(?:\d+|DEP)\.\d+)\s", text, re.MULTILINE))
    if not modeled or not blob:
        raise SpecError(f"{SPECS.relative_to(REPO)} 缺 被建模文件 或 blob 行")
    if declared != PROPERTIES:
        raise SpecError(f"规约声明 {declared}，模型实现 {PROPERTIES}")
    return modeled.group(1), blob.group(1)


def current_blob(path):
    out = subprocess.run(
        ["git", "hash-object", str(REPO / path)],
        capture_output=True, text=True, check=True,
    )
    return out.stdout.strip()
