# -*- coding: utf-8 -*-
"""生成 doc/intent_matrix.md：意图 → 用例。

矩阵是构建产物，不手写。CI 跑 ``--check``：生成结果与仓库里的文件不一致就红。

    python scripts/intent_matrix.py --write     # 重新生成
    python scripts/intent_matrix.py --check     # CI 用
"""

# Standard Library
import argparse
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
INTENTS = REPO / "doc" / "intents.md"
MATRIX = REPO / "doc" / "intent_matrix.md"
TESTS = REPO / "tests"

INTENT_RE = re.compile(r"^## (INT-\d+)\s+(.+)$", re.MULTILINE)
STATUS_RE = re.compile(r"^- 状态：(\S+)", re.MULTILINE)
TAG_RE = re.compile(r"^# 意图：(\d+)\n(?:@[^\n]*\n)*def (test_\w+)\(", re.MULTILINE)

HEADER = """# 意图用例矩阵（自动生成，勿手改）

生成：`python scripts/intent_matrix.py --write`
校验：`python scripts/intent_matrix.py --check`（CI 跑它，手改或忘记重新生成都会红）

| 意图 | 标题 | 状态 | 用例 |
|---|---|---|---|
"""


def _intents():
    text = INTENTS.read_text(encoding="utf-8")
    matches = list(INTENT_RE.finditer(text))
    rows = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[match.start():end]
        status = STATUS_RE.search(body)
        rows.append((match.group(1), match.group(2).strip(), status.group(1) if status else "未知"))
    return rows


def _cases():
    grouped = {}
    for path in sorted(TESTS.glob("test_*.py")):
        if path.name == "test_doc_traceability.py":
            continue
        for match in TAG_RE.finditer(path.read_text(encoding="utf-8")):
            grouped.setdefault(f"INT-{match.group(1)}", []).append(
                f"`{path.name}::{match.group(2)}`"
            )
    return grouped


def render() -> str:
    cases = _cases()
    lines = [HEADER]
    for name, title, status in _intents():
        refs = "<br>".join(cases.get(name, [])) or "——"
        lines.append(f"| {name} | {title} | {status} | {refs} |\n")
    lines.append(f"\n共 {len(_intents())} 条意图，"
                 f"{sum(len(v) for v in cases.values())} 条用例。\n")
    return "".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()

    rendered = render()
    if args.write:
        MATRIX.write_text(rendered, encoding="utf-8")
        print(f"写入 {MATRIX.relative_to(REPO)}")
        return 0
    if args.check:
        current = MATRIX.read_text(encoding="utf-8") if MATRIX.exists() else ""
        if current != rendered:
            print("矩阵已过期：跑 `python scripts/intent_matrix.py --write` 后提交", file=sys.stderr)
            return 1
        print("矩阵是最新的")
        return 0
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
