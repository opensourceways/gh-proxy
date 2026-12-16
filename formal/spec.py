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

# 被建模（形式化）的性质编号；顺序必须与规约里 `## S3-0x` 的出现顺序一致。
# 穷举矩阵里的性质（S1-01..04、S2-09）与 TLA+ 的 S5-01 不在这里。
PROPERTIES = ("S3-01", "S3-02", "S3-03")


class SpecError(Exception):
    """规约与模型对不上（入口按 config-error 退出 4）。"""


def read_spec():
    """返回 [(被建模文件, 规约记录的 blob), ...]。"""
    text = SPECS.read_text(encoding="utf-8")
    modeled = re.findall(r"^- 被建模文件：`([^`]+)`", text, re.MULTILINE)
    blobs = re.findall(r"^- blob：`([0-9a-f]{40})`", text, re.MULTILINE)
    declared = tuple(re.findall(r"^## (S\d-\d+)\s", text, re.MULTILINE))
    if not modeled or len(modeled) != len(blobs):
        raise SpecError(
            f"{SPECS.relative_to(REPO)} 的被建模文件 {len(modeled)} 个、blob {len(blobs)} 个，对不上")
    if declared != PROPERTIES:
        raise SpecError(f"规约声明 {declared}，模型实现 {PROPERTIES}")
    return list(zip(modeled, blobs))


def current_blob(path):
    out = subprocess.run(
        ["git", "hash-object", str(REPO / path)],
        capture_output=True, text=True, check=True,
    )
    return out.stdout.strip()


class Result:
    """结论累计：每条性质的违反次数、首个反例、是否无结论。"""

    def __init__(self, properties):
        self.counts = {name: 0 for name in properties}
        self.first = {}
        self.total = 0
        self.incomplete = False

    def violate(self, name, detail):
        self.counts[name] += 1
        self.first.setdefault(name, detail)
