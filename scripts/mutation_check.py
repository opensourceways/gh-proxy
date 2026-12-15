# -*- coding: utf-8 -*-
"""改坏验证：不做改坏时用例必须绿，改坏后必须红。

用法：``python scripts/mutation_check.py [--only S1-01]``

对每条登记行：
1. 用原代码跑 ``must_fail``，必须通过；
2. 复制 ``app/`` 到临时目录并按 ``find`` → ``replace`` 改坏，用改坏后的 app 再跑同一条用例，必须失败；
3. ``find`` 在 ``app/main.py`` 里必须恰好出现一次（否则改坏静默失效）。
"""

# Standard Library
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests"))
from mutation_registry import ROWS  # noqa: E402


def run_case(case: str, cwd: Path, pythonpath: str = "") -> subprocess.CompletedProcess:
    env = dict(os.environ)
    if pythonpath:
        env["PYTHONPATH"] = pythonpath
    return subprocess.run(
        [sys.executable, "-m", "pytest", case, "-q", "-p", "no:cacheprovider"],
        cwd=cwd, env=env, capture_output=True, text=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="", help="只跑某条性质，如 S1-01")
    args = parser.parse_args()

    sources = {}
    failures = []
    for row in ROWS:
        if args.only and row["property"] != args.only:
            continue
        target = row.get("file", "app/main.py")
        if target not in sources:
            sources[target] = (REPO / target).read_text(encoding="utf-8")
        source = sources[target]
        hits = source.count(row["find"])
        if hits != 1:
            failures.append(f"{row['property']}: find 出现 {hits} 次（必须恰好 1 次）")
            continue

        normal = run_case(row["must_fail"], REPO)
        if normal.returncode != 0:
            failures.append(f"{row['property']}: 未改坏时用例就红 -> {row['must_fail']}")
            continue

        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(REPO / "app", Path(tmp) / "app")
            mutated = Path(tmp) / target
            mutated.parent.mkdir(parents=True, exist_ok=True)
            mutated.write_text(source.replace(row["find"], row["replace"], 1), encoding="utf-8")
            # cwd 必须是改坏后的目录：python -m pytest 会把 cwd 放在 sys.path[0]，
            # 否则 import app 仍解析到仓库里未改坏的那份
            case_path = REPO / row["must_fail"].replace("::", "::")
            broken = run_case(str(case_path), Path(tmp), pythonpath=str(REPO))
        if broken.returncode == 0:
            failures.append(f"{row['property']}: 改坏后用例仍然绿 -> {row['must_fail']}")
        else:
            print(f"OK  {row['property']}  改坏后变红：{row['must_fail']}")

    if failures:
        print("\n".join("FAIL " + f for f in failures), file=sys.stderr)
        return 1
    print(f"全部通过（{len([r for r in ROWS if not args.only or r['property'] == args.only])} 行）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
