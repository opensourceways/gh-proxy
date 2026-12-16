# -*- coding: utf-8 -*-
"""形式化检查入口：读规约 → STALE → 跑容量模型与 Z3 证明 → 退出码。

    python scripts/formal_check.py                  # 容量三条 + Z3 定理
    python scripts/formal_check.py --slots 2000 --read-timeout 60 --somaxconn 128 \
        --listen 511 --uvicorn-backlog 2048

规约在 `doc/specs.md`（声明式输入），模型在 `formal/`：

- `formal/capacity.py`：部署容量模型（槽位 K、proxy_read_timeout、backlog、连接数）；
- `formal/proof.py`：容量上界的 Z3 复核（∀T、∀c）。

透传矩阵与上游不可达矩阵在 `tests/`（pytest job），不是形式化验证；
ASGI 占用/活动性的模型检测在 `formal/tla/`（tla job）。

结论与退出码（设计 D4）：

| 结论 | 退出码 |
|---|---|
| violation（找到反例） | 1 |
| stale（模型与代码不同步） | 2 |
| 无结论（超时没跑完） | 3 |
| config-error（规约与模型对不上） | 4 |
| 界限内通过 | 0 |

结论只打印进 CI 日志与 job summary，不写回 `doc/specs.md`。
"""

# Standard Library
import argparse
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

# Local Modules
from formal import capacity, spec  # noqa: E402
from formal.spec import Result  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--slots", "--workers", dest="slots", type=int,
                        help="单独判定一组配置：并发槽位 K（GH_PROXY_MAX_INFLIGHT）")
    parser.add_argument("--read-timeout", type=int, help="proxy_read_timeout（秒）")
    parser.add_argument("--somaxconn", type=int, help="net.core.somaxconn")
    parser.add_argument("--listen", type=int, help="nginx listen backlog")
    parser.add_argument("--uvicorn-backlog", type=int, help="uvicorn --backlog")
    parser.add_argument("--connections", type=int, help="nginx 可用连接总数")
    parser.add_argument("--upstream", type=int, help="上游单请求耗时（秒），默认取 fixture 的 8")
    args = parser.parse_args()

    try:
        pairs = spec.read_spec()
    except spec.SpecError as exc:
        print(f"FORMAL_RESULT: config-error（{exc}）")
        return 4

    for modeled, recorded in pairs:
        current = spec.current_blob(modeled)
        if current != recorded:
            print(f"FORMAL_RESULT: stale（{modeled} 的 blob 变了："
                  f"规约记 {recorded[:12]}，当前 {current[:12]}）")
            print("模型没跟上代码：复审后更新 doc/specs.md 的 blob 行。")
            return 2

    if args.slots:
        cfg = capacity.deployment_config(
            somaxconn=args.somaxconn, slots=args.slots,
            read_timeout=args.read_timeout, listen=args.listen,
            uvicorn_backlog=args.uvicorn_backlog,
            connections=args.connections)
        if args.upstream:
            cfg["delay"] = args.upstream
        judged = capacity.run_profile(cfg)
        return 1 if any(judged.counts.values()) else 0

    result = spec.Result(spec.PROPERTIES)
    started = time.monotonic()
    capacity.run(result)

    elapsed = time.monotonic() - started
    for name in spec.PROPERTIES:
        mark = "OK" if not result.counts[name] else f"违反 {result.counts[name]} 次"
        print(f"  {name}  {mark}")

    if any(result.counts.values()):
        print("FORMAL_RESULT: violation")
        for name in spec.PROPERTIES:
            if result.counts[name]:
                print(f"  {name} 首个反例：{result.first[name]}")
        return 1
    if result.incomplete:
        print("FORMAL_RESULT: incomplete（有定理没证出来）")
        print("⚠️ 无结论 ≠ 通过：拦合并（退出 3）。收紧断言或换更强的求解器设置。")
        return 3
    print(f"FORMAL_RESULT: proved（容量三条成立且定理全部证出，{elapsed:.2f}s）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
