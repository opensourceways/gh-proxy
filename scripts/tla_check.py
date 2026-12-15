# -*- coding: utf-8 -*-
"""跑 TLA+ 模型检测（TLC）：两份配置，一份必须通过、一份必须违反。

    python scripts/tla_check.py

模型：`formal/tla/GhProxyWorkers.tla`（worker 占用与活性）；
状态机怎么被遍历、活性怎么靠找环判定，见该模块头注释。

| 配置 | 建模的行为 | 期望 |
|---|---|---|
| `fair.cfg` | 回源有超时（要实现的代理行为） | 活性成立，TLC 报 "No error" |
| `nolimit.cfg` | 当前 `app/main.py`（回源无超时） | 活性被违反，TLC 给出反例 |

第二份跑不出失败，说明模型根本没在检查活性——那比不跑更糟，所以按红处理。

依赖：JVM（17+）与 `tla2tools.jar`。查找顺序：
`JAVA` / `JAVA_HOME/bin/java` / PATH 里的 `java`；
`TLA2TOOLS` / `.tla/tla2tools.jar`。找不到按 config-error 退出 4。
"""

# Standard Library
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TLA_DIR = REPO / "formal" / "tla"
NO_ERROR = "No error has been found"
VIOLATED = "was violated"

# (配置, 期望, 期望成立的说明)
CASES = (
    ("fair.cfg", "pass", "回源有超时 → 活性成立"),
    ("nolimit.cfg", "fail", "回源无超时 → 活性被违反（backlog#3376 的形态）"),
)


def find_java():
    explicit = os.environ.get("JAVA")
    if explicit and Path(explicit).exists():
        return explicit
    home = os.environ.get("JAVA_HOME")
    if home and (Path(home) / "bin" / "java").exists():
        return str(Path(home) / "bin" / "java")
    return shutil.which("java")


def find_jar():
    explicit = os.environ.get("TLA2TOOLS")
    if explicit and Path(explicit).exists():
        return Path(explicit).resolve()  # TLC 的 cwd 是 formal/tla，相对路径会解析错
    for candidate in (REPO / ".tla" / "tla2tools.jar", REPO / "tla2tools.jar"):
        if candidate.exists():
            return candidate.resolve()
    return None


def run_tlc(java, jar, config):
    return subprocess.run(
        [java, "-cp", str(jar), "tlc2.TLC", "-config", config, "-workers", "1",
         "GhProxyWorkers.tla"],
        cwd=TLA_DIR, capture_output=True, text=True, timeout=600,
    )


def main() -> int:
    java, jar = find_java(), find_jar()
    if not java:
        print("TLA_RESULT: config-error（找不到 java：装 JVM 17+ 或设 JAVA）")
        return 4
    if jar is None:
        print("TLA_RESULT: config-error（找不到 tla2tools.jar：设 TLA2TOOLS 或放到 .tla/）")
        return 4

    failures = []
    for config, expectation, why in CASES:
        out = run_tlc(java, jar, config)
        text = out.stdout + out.stderr
        passed = NO_ERROR in text and out.returncode == 0
        violated = VIOLATED in text
        if expectation == "pass" and not passed:
            failures.append(f"{config} 应当通过却失败（{why}）\n{text[-1500:]}")
        elif expectation == "fail" and not violated:
            failures.append(f"{config} 应当被违反却通过了——模型没在检查活性（{why}）\n{text[-1500:]}")
        else:
            verdict = "通过" if expectation == "pass" else "违反（预期）"
            print(f"OK  {config}  {verdict}：{why}")

    if failures:
        print("\n".join("FAIL " + f for f in failures), file=sys.stderr)
        return 1
    print(f"TLA_RESULT: 两份配置符合预期（{len(CASES)} 份）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
