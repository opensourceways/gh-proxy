# -*- coding: utf-8 -*-
"""打印「性质 → 用例」矩阵；--check 只报问题，不落盘。

    python scripts/intent_matrix.py            # 打印整张矩阵，人工看
    python scripts/intent_matrix.py --check    # CI：标了「通过 / 在线通过」却没有用例 → 退出 1

性质由用例上方的一行或多行 `# 性质：P-<意图号>.<序号> <一句话>` 声明；
意图号必须能在 `doc/intents.md` 里找到，状态从那份台账读。
不写文件：矩阵每次现算，避免多一个需要重新生成的产物。
"""

# Standard Library
import argparse
import os
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
INTENT_RE = re.compile(r"^## (INT-\d+)\s+(.+)$", re.MULTILINE)
STATUS_RE = re.compile(r"^- 状态：(\S+)", re.MULTILINE)
PROP_TAG_RE = re.compile(
    r"((?:^# 性质：(P-\d+\.\d+)\s+(.+)\n)+)((?:@[^\n]*\n)*)def (test_\w+)\(",
    re.MULTILINE)
PROP_LINE_RE = re.compile(r"^# 性质：(P-\d+\.\d+)\s+(.+)$", re.MULTILINE)


def intents():
    text = (REPO / "doc" / "intents.md").read_text(encoding="utf-8")
    out = {}
    for match in INTENT_RE.finditer(text):
        tail = text[match.start():]
        status = STATUS_RE.search(tail)
        out[match.group(1)] = (match.group(2).strip(), status.group(1) if status else "未知")
    return out


def properties():
    """{P-04.1: (一句话, [文件::用例, ...])}。"""
    out = {}
    for path in sorted((REPO / "tests").glob("test_*.py")):
        if path.name == "test_doc_traceability.py":
            continue
        text = path.read_text(encoding="utf-8")
        for match in PROP_TAG_RE.finditer(text):
            for pid, sentence in PROP_LINE_RE.findall(match.group(1)):
                entry = out.setdefault(pid, (sentence.strip(), []))
                entry[1].append(f"{path.name}::{match.group(5)}")
    return out


def intent_of(pid):
    head = pid.split(".", 1)[0]
    return None if head == "P-DEP" else f"INT-{head[2:]}"


def emit(level, message):
    if os.environ.get("GITHUB_ACTIONS"):
        print(f"::{level}::{message}")
    else:
        print(message, file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()

    intents_map, props = intents(), properties()
    covered = {intent_of(pid) for pid in props} - {None}
    problems = [
        f"{name}（{status}）没有任何用例挂到它的性质上"
        for name, (title, status) in intents_map.items()
        if status in ("通过", "在线通过") and name not in covered
    ]
    if args.check:
        for problem in problems:
            emit("error", problem)
        print(f"性质 {len(props)} 条，用例 {len({c for v in props.values() for c in v[1]})} 条")
        return 1 if problems else 0

    for pid in sorted(props):
        sentence, cases = props[pid]
        print(f"\n## {pid} {sentence}")
        for case in cases:
            print(f"  - {case}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
