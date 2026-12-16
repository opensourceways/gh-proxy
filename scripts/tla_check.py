# -*- coding: utf-8 -*-
"""跑 TLA+ 模型检测（TLC）：2 个模型、7 份配置，各带期望。

模型在 `formal/tla/`，状态机怎么被遍历、活性怎么靠找环判定，见各模块头注释。

模型有两个（都是 ASGI 版；已经没有 worker 概念）：
- `GhProxyAsync.tla`：显式槽位 + 超时 + 断开取消 + 涓流；
- `GhProxyStreaming.tla`：流式转发的内存 / fd 有界。

每份配置都配「必须通过」或「必须违反」的期望：

| 模型 | 配置 | 建模的行为 | 期望 |
|---|---|---|---|
| Async | `async.cfg` | 槽位上限 + 超时 + 取消 | 三条性质都成立 |
| Async | `stuck.cfg` | 有上限但无超时、不能取消、无低速 | `SlotRelease` 必被违反；`AllAnswered` 必须成立 |
| Async | `trickle.cfg` | 读超时开，但上游涓流、无速率下限 | `SlotRelease` 必被违反；`AllAnswered` 必须成立 |
| Async | `trickle_ok.cfg` | 同上但打开速率下限 | 通过 |
| Async | `nocap.cfg` | 不设上限 | 通过（`CapInvariant` 在不设上限时没有内容） |
| Streaming | `streaming.cfg` | G5：每请求最多一个 chunk 缓冲，内存/fd 有界 | 通过 |
| Streaming | `buffer_all.cfg` | 反控：整体读入内存（BadBuffering） | `Safety` 必被违反 |

`stuck.cfg` / `trickle.cfg` 的 `AllAnswered` 必须成立是建模重点：
真实事故里客户端全都拿到了 504，不是「请求没有结果」，而是槽位被永久占住。
如果 `AllAnswered` 也报违反，说明模型把 504 那层又漏了；如果该违反的性质没被违反，
说明模型没在检查释放——两种情况都按红处理。

依赖：JVM（17+）与 `tla2tools.jar`。查找顺序：`JAVA` / `JAVA_HOME/bin/java` / PATH 的 `java`；
`TLA2TOOLS` / `.tla/tla2tools.jar`。找不到按 config-error 退出 4。

判定除 TLC 文本外，还核对配置实际声明的 `INVARIANT`/`PROPERTY` 与返回码；
正例删掉性质、把 state-level formula 当 `PROPERTY` 用，都会变红。
"""

# Standard Library
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TLA_DIR = REPO / "formal" / "tla"
NO_ERROR = "No error has been found"
STATE_LEVEL_AS_PROPERTY = "is a state-level formula, but it was used as a PROPERTY"

# (模块, 配置, 必须出现的片段, 不许出现的片段, 配置必须声明的项, 是否期望正常退出, 说明)
CASES = (
    ("GhProxyAsync.tla", "async.cfg",
     (NO_ERROR,),
     ("was violated", "is violated"),
     ("INVARIANT Safety", "INVARIANT CapInvariant",
      "PROPERTY AllAnswered", "PROPERTY SlotRelease"),
     True,
     "ASGI 版：槽位上限 + 超时 + 取消 → 三条性质都成立"),
    ("GhProxyAsync.tla", "stuck.cfg",
     ("Temporal property SlotRelease was violated",),
     ("AllAnswered was violated", "Invariant Safety is violated"),
     ("INVARIANT Safety", "PROPERTY AllAnswered", "PROPERTY SlotRelease"),
     False,
     "ASGI 版：无超时、不能取消 → 槽位泄漏，但客户端仍都拿到 504"),
    ("GhProxyAsync.tla", "trickle.cfg",
     ("Temporal property SlotRelease was violated",),
     ("AllAnswered was violated", "Invariant Safety is violated"),
     ("INVARIANT Safety", "PROPERTY AllAnswered", "PROPERTY SlotRelease"),
     False,
     "ASGI 版：读超时开着也抓不到涓流（无速率下限）→ 槽位泄漏"),
    ("GhProxyAsync.tla", "trickle_ok.cfg",
     (NO_ERROR,),
     ("was violated", "is violated"),
     ("INVARIANT Safety", "INVARIANT CapInvariant",
      "PROPERTY AllAnswered", "PROPERTY SlotRelease"),
     True,
     "ASGI 版：打开速率下限 → 涓流被中断，槽位归还"),
    ("GhProxyAsync.tla", "nocap.cfg",
     (NO_ERROR,),
     ("was violated", "is violated"),
     ("INVARIANT Safety", "INVARIANT CapInvariant",
      "PROPERTY AllAnswered", "PROPERTY SlotRelease"),
     True,
     "ASGI 版：不设上限 → 通过（CapInvariant 此时没有内容）"),
    ("GhProxyStreaming.tla", "streaming.cfg",
     (NO_ERROR,),
     ("was violated", "is violated"),
     ("INVARIANT Safety",),
     True,
     "G5 流式转发：每请求最多一个 chunk 缓冲 → 内存与 fd 有界"),
    ("GhProxyStreaming.tla", "buffer_all.cfg",
     ("Invariant Safety is violated",),
     ("No error has been found",),
     ("INVARIANT Safety",),
     False,
     "G5 反控：整体读入内存 → Safety 必被违反"),
)


def find_java():
    explicit = os.environ.get("JAVA")
    if explicit and Path(explicit).exists():
        return str(Path(explicit).resolve())
    home = os.environ.get("JAVA_HOME")
    if home and (Path(home) / "bin" / "java").exists():
        return str((Path(home) / "bin" / "java").resolve())
    found = shutil.which("java")
    return str(Path(found).resolve()) if found else None


def find_jar():
    explicit = os.environ.get("TLA2TOOLS")
    if explicit and Path(explicit).exists():
        return Path(explicit).resolve()  # TLC 的 cwd 是 formal/tla，相对路径会解析错
    for candidate in (REPO / ".tla" / "tla2tools.jar", REPO / "tla2tools.jar"):
        if candidate.exists():
            return candidate.resolve()
    return None


def run_tlc(java, jar, module, config):
    return subprocess.run(
        [java, "-cp", str(jar), "tlc2.TLC", "-config", config, "-workers", "1", module],
        cwd=TLA_DIR, capture_output=True, text=True, timeout=600,
    )


def config_declarations(path):
    """配置里实际声明的 INVARIANT/PROPERTY 行（去掉注释与空行）。"""
    return {
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if re.match(r"^(INVARIANT|PROPERTY)\s+", line.strip())
    }


def main() -> int:
    java, jar = find_java(), find_jar()
    if not java:
        print("TLA_RESULT: config-error（找不到 java：装 JVM 17+ 或设 JAVA）")
        return 4
    if jar is None:
        print("TLA_RESULT: config-error（找不到 tla2tools.jar：设 TLA2TOOLS 或放到 .tla/）")
        return 4

    failures = []
    for module, config, required, forbidden, declarations, expect_ok, why in CASES:
        out = run_tlc(java, jar, module, config)
        text = out.stdout + out.stderr
        missing = [needle for needle in required if needle not in text]
        unexpected = [needle for needle in forbidden if needle in text]
        if STATE_LEVEL_AS_PROPERTY in text:
            unexpected.append(STATE_LEVEL_AS_PROPERTY)
        declared = config_declarations(TLA_DIR / config)
        missing_decl = [needle for needle in declarations if needle not in declared]
        wrong_rc = (out.returncode == 0) != expect_ok
        if missing or unexpected or missing_decl or wrong_rc:
            detail = []
            if missing:
                detail.append(f"缺少「{'、'.join(missing)}」")
            if unexpected:
                detail.append(f"不该出现「{'、'.join(unexpected)}」")
            if missing_decl:
                detail.append(f"配置缺少「{'、'.join(missing_decl)}」")
            if wrong_rc:
                detail.append(f"返回码 {out.returncode}，"
                              f"期望 {'0' if expect_ok else '非 0'}")
            failures.append(f"{module} + {config}：{'；'.join(detail)}（{why}）\n{text[-1500:]}")
        else:
            print(f"OK  {module} + {config}  {why}")

    if failures:
        print("\n".join("FAIL " + f for f in failures), file=sys.stderr)
        return 1
    print(f"TLA_RESULT: {len(CASES)} 份配置符合预期")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
