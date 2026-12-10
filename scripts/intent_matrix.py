# -*- coding: utf-8 -*-
"""打印「意图 → 用例」矩阵；--check 只报问题，不落盘（与 git-cdn 同形态）。

    python scripts/intent_matrix.py            # 打印整张矩阵，人工看
    python scripts/intent_matrix.py --check    # CI：标了「通过」却没有用例 → 退出 1

不写文件：矩阵每次现算，避免多一个需要重新生成的产物。
在 GitHub Actions 里用 ::warning:: / ::error:: 输出，PR 页面能直接看到。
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
TAG_RE = re.compile(r"^# 意图：(\d+)\n(?:@[^\n]*\n)*def (test_\w+)\(", re.MULTILINE)


def intents():
    text = (REPO / "doc" / "intents.md").read_text(encoding="utf-8")
    out = {}
    for match in INTENT_RE.finditer(text):
        tail = text[match.start():]
        status = STATUS_RE.search(tail)
        out[match.group(1)] = (match.group(2).strip(), status.group(1) if status else "未知")
    return out


def cases():
    grouped = {}
    for path in sorted((REPO / "tests").glob("test_*.py")):
        if path.name == "test_doc_traceability.py":
            continue
        for match in TAG_RE.finditer(path.read_text(encoding="utf-8")):
            grouped.setdefault(f"INT-{match.group(1)}", []).append(
                f"{path.name}::{match.group(2)}"
            )
    return grouped


def emit(level: str, message: str) -> None:
    if os.environ.get("GITHUB_ACTIONS"):
        print(f"::{level}::{message}")
    else:
        print(message, file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()

    intents_map, cases_map = intents(), cases()
    problems = [
        f"{name}（{status}）没有任何用例" for name, (title, status) in intents_map.items()
        if status in ("通过", "在线通过") and not cases_map.get(name)
    ]
    if args.check:
        for problem in problems:
            emit("error", problem)
        print(f"意图 {len(intents_map)} 条，用例 {sum(len(v) for v in cases_map.values())} 条")
        return 1 if problems else 0

    for name, (title, status) in intents_map.items():
        print(f"\n## {name} {title}（{status}）")
        for case in cases_map.get(name, []):
            print(f"  - {case}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
