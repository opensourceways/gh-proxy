# -*- coding: utf-8 -*-
"""容器级集成测试：生产 nginx.conf + 生产 env 下的镜像行为。

    python scripts/container_check.py                    # docker build 本仓库 Dockerfile
    python scripts/container_check.py --image <image>    # 用现成镜像（本地验证用）

断言：

| 编号 | 断言 | 为什么 |
|---|---|---|
| C0 | 接口约定（nginx→uvicorn）：透传、query、出站头、Location、403、favicon | 换框架语义不变 |
| C1 | 上游 404 + 约 5.5KB 响应头必须原样到客户端 | #2478：4k 缓冲下 nginx 吞掉真实状态码；生产用 64k |
| C3 | 2000 并发：5min 无 502/500/504，10min 全部消化 | 容量与排队 |
| C4 | 接口约定（直连 uvicorn） | 不经 nginx 的同一套断言 |
| C5 | 826MB 响应：uvicorn 的 RSS 与 fd 有界（G5/T5） | 不随 body 线性增长 |
| C6 | 涓流（每 30s 1 字节）：速率下限中断并归还槽位（§4.1/T4） | 读超时抓不到涓流 |
| C7 | 持续 200 QPS 60s（12000 个请求）：无 502/500/504（S4） | 吞吐回归 |
| 负控 | `--negative-control read_timeout` / `somaxconn`：C3 必须红 | 证明 C3 对回源超时 / accept 队列敏感 |

容器里跑的是本仓库镜像（默认现构建），覆盖项与生产一致：
`tests/integration/nginx.prod.conf`（生产 nginx.conf 副本）与
`GH_PROXY_MAX_INFLIGHT=2000`（ASGI 的并发槽位）。
假上游 `tests/integration/origin.py` 提供 import 阶段的首页与 favicon，
所以**不需要真实出网**。

测不到：ingress / ELB / WAF、节点 sysctl、真实上游网络。
"""

# Standard Library
import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FIXTURES = REPO / "tests" / "integration"
NAME = "gh-proxy-container-check"
LOGS = REPO / ".container-check" / "nginx-logs"

HOSTS = ("github.com", "raw.githubusercontent.com", "hunshcn.github.io")
PROD_ENV = {
    # ASGI 版没有 worker 概念，并发上限是显式槽位（app/asgi.py）
    "GH_PROXY_MAX_INFLIGHT": "2000",
}
# spec：2000 并发；5 分钟内不许 502/500/504；10 分钟内 2000 个必须全部消化完
# S3-01 的 effective backlog 下限：C3 本地实测 64/128 稳定 2000/2000；
# 32 重复实跑既有 502/500 也有 2000/2000，不作稳定下限；8 可稳定触发负控
MIN_BACKLOG = 64
NEGATIVE_SOMAXCONN = 8
CPU_LIMIT = "2"      # 与生产 Pod 的 CPU limit 一致
TOLERANCE = 0.15     # 实测排空时间与模型预测的允许偏差
BURST = 2000
ORIGIN_DELAY = 8     # 假上游每个请求耗时（秒）
BIG_BYTES = 826 * 1024 * 1024   # G5 大响应体：826MB 级
TRICKLE_INTERVAL = 30           # §4.1 涓流：每 30s 1 字节（读超时 300s 不会触发）
TRICKLE_LENGTH = 1000000
SUSTAINED_QPS = 200             # S4：持续 200 QPS
SUSTAINED_SECONDS = 60          # S4：持续 60 秒（12000 个请求）
FAST_DELAY = 0.3                # 假上游 fast 路由的延迟（≈生产 p50 0.325s）
CONTAINER_PROPERTIES = ("S4-01",)  # 只有容器 C7 看护的性质
NO_ERROR_WINDOW = 300
CONSUME_WINDOW = 600
CLIENT_TIMEOUT = 660  # 比 10 分钟窗口略长：超时即视为没消化完
NEGATIVE_CLIENT_TIMEOUT = 120  # 反控只问「会不会可见地失败」，不必等满 10 分钟

START_CMD = (
    "python3 /fixtures/origin.py 443 & sleep 2; "
    "cp /fixtures/nginx.main.conf /etc/nginx/nginx.conf; "
    "cp /fixtures/nginx.prod.conf /etc/nginx/conf.d/nginx.conf; "
    "exec /start.sh"
)


def run(cmd, timeout=120, **kwargs):
    """所有外部命令都带超时：docker exec 挂住时不能让整条检查卡死。"""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kwargs)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", f"命令超时（{timeout}s）：{' '.join(cmd[:3])}")


def make_certs(directory: Path):
    san = directory / "san.ext"
    san.write_text("subjectAltName=" + ",".join(f"DNS:{h}" for h in HOSTS) + "\n",
                   encoding="utf-8")
    run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
         "-keyout", str(directory / "ca.key"), "-out", str(directory / "ca.pem"),
         "-days", "2", "-subj", "/CN=gh-proxy-ci-ca"], check=True)
    run(["openssl", "req", "-newkey", "rsa:2048", "-nodes",
         "-keyout", str(directory / "server.key"), "-out", str(directory / "server.csr"),
         "-subj", "/CN=github.com"], check=True)
    run(["openssl", "x509", "-req", "-in", str(directory / "server.csr"),
         "-CA", str(directory / "ca.pem"), "-CAkey", str(directory / "ca.key"),
         "-CAcreateserial", "-out", str(directory / "server.pem"),
         "-days", "2", "-extfile", str(san)], check=True)


def certs_dir() -> Path:
    """证书必须放在仓库目录下：容器把宿主路径 bind mount 进来，
    而沙箱的 /tmp 是 tmpfs，docker daemon 看不到它。"""
    directory = REPO / ".container-check"
    if directory.exists():
        shutil.rmtree(directory)
    directory.mkdir()
    return directory


# 只跑 C3；两条都必须让 C3 变红。fd 那条试过两次（1024 / 512）都变红，
# 但 nginx 日志里没有任何 fd 或连接槽位耗尽记录，失败机制对不上，已撤掉
NEGATIVE_CONTROLS = ("read_timeout", "somaxconn")


def broken_fixtures(kind: str, workdir: Path) -> Path:
    """把 fixture 拷到临时目录并改坏一处，返回该目录（挂成 /fixtures）。"""
    target = workdir / "fixtures"
    shutil.copytree(FIXTURES, target)
    conf = target / "nginx.prod.conf"
    main_conf = target / "nginx.main.conf"
    if kind == "read_timeout":
        conf.write_text(conf.read_text(encoding="utf-8")
                        .replace("proxy_read_timeout 600s;", "proxy_read_timeout 5s;"),
                        encoding="utf-8")
    return target


def start_container(image: str, certs: Path, logs: Path, fixtures: Path = FIXTURES,
                    nofile: str = "16384", sysctls=None):
    run(["docker", "rm", "-f", NAME])
    cmd = ["docker", "run", "-d", "--name", NAME]
    for host in HOSTS:
        cmd += ["--add-host", f"{host}:127.0.0.1"]
    cmd += ["-v", f"{certs}:/certs:ro", "-v", f"{fixtures}:/fixtures:ro",
            "-v", f"{logs}:/var/log/nginx",
            "--ulimit", f"nofile={nofile}:{nofile}",
            # 生产 Pod 的 CPU limit 是 2；容器同样限流，避免在 20 核宿主上测出假通过
            "--cpus", CPU_LIMIT,
            "-e", "REQUESTS_CA_BUNDLE=/certs/ca.pem",
            "-e", f"ORIGIN_DELAY={ORIGIN_DELAY}",
            "-e", f"ORIGIN_BIG_BYTES={BIG_BYTES}",
            "-e", f"TRICKLE_INTERVAL={TRICKLE_INTERVAL}",
            "-e", f"TRICKLE_LENGTH={TRICKLE_LENGTH}",
            "-e", f"ORIGIN_FAST_DELAY={FAST_DELAY}"]
    for key, value in (sysctls or {}).items():
        cmd += ["--sysctl", f"{key}={value}"]
    for key, value in PROD_ENV.items():
        cmd += ["-e", f"{key}={value}"]
    cmd += [image, "sh", "-c", START_CMD]
    result = run(cmd)
    if result.returncode != 0:
        print("起容器失败：", result.stderr.strip())
        raise SystemExit(1)
    return result.stdout.strip()[:12]


def exec_in_container(script: str, timeout=60):
    return run(["docker", "exec", NAME, "python3", "-c", script], timeout=timeout)


def wait_ready(timeout=90):
    deadline = time.monotonic() + timeout
    probe = ("import urllib.request;"
             "print(urllib.request.urlopen('http://127.0.0.1:80/', timeout=5).status)")
    while time.monotonic() < deadline:
        result = exec_in_container(probe)
        if result.returncode == 0 and result.stdout.strip() == "200":
            return True
        time.sleep(2)
    print("容器未就绪：", result.stderr.strip()[:300])
    return False



def check_c0(base="http://127.0.0.1:80"):
    """接口约定：只从网络边界断言，不碰应用内部对象。

    链路是真实的：客户端 → nginx → uWSGI → app → 假上游（容器内 HTTPS）。
    断言五件事：透传的状态/body/头、query 到达上游、出站头（Host/客户端头）、
    Location 改写、非法路径 403 与 favicon 不进上游。

    `base` 可指向别的入口：C4 用它对 ASGI（uvicorn）跑同一套断言。
    """
    script = (
        "import json,urllib.request,urllib.error\n"
        f"BASE='{base}'\n"
        "class NoRedirect(urllib.request.HTTPRedirectHandler):\n"
        "    def redirect_request(self,*a,**k): return None\n"
        "OPENER=urllib.request.build_opener(NoRedirect)\n"
        "def get(path,headers=None):\n"
        "    req=urllib.request.Request(BASE+path,headers=headers or {})\n"
        "    try:\n"
        "        r=OPENER.open(req,timeout=30)\n"
        "        return r.status,{k.lower():v for k,v in r.headers.items()},r.read()\n"
        "    except urllib.error.HTTPError as e:\n"
        "        return e.code,{k.lower():v for k,v in e.headers.items()},e.read()\n"
        "out={}\n"
        "s,h,b=get('/github.com/octocat/Hello-World/archive/master.zip')\n"
        "out['passthrough']={'status':s,'body':b.decode('utf-8','replace'),"
        "'x_github':h.get('x-github-0'),'headers':sorted(h.keys())}\n"
        "s,h,b=get('/github.com/octocat/Hello-World/archive/echo?token=abc123',"
        "{'X-Client-Probe':'contract'})\n"
        "out['echo']={'status':s,'body':json.loads(b)}\n"
        "s,h,b=get('/github.com/octocat/Hello-World/archive/redirect')\n"
        "out['redirect']={'status':s,'location':h.get('location'),'headers':sorted(h.keys())}\n"
        "s,_,_=get('/example.com/a/b/c')\n"
        "out['invalid']=s\n"
        "s,_,_=get('/favicon.ico')\n"
        "out['favicon']=s\n"
        "print(json.dumps(out))\n"
    )
    result = exec_in_container(script)
    if result.returncode != 0:
        return False, f"请求失败：{result.stderr.strip()[:200]}"
    data = json.loads(result.stdout.strip())

    problems = []
    passthrough = data["passthrough"]
    if passthrough["status"] != 404:
        problems.append(f"透传状态码 {passthrough['status']}，期望 404")
    if passthrough["body"] != "Not Found":
        problems.append(f"透传 body 被改：{passthrough['body'][:60]!r}")
    if not passthrough["x_github"]:
        problems.append("上游头 X-GitHub-0 没到客户端")

    echo = data["echo"]["body"]
    if data["echo"]["status"] != 200:
        problems.append(f"echo 状态码 {data['echo']['status']}")
    if "token=abc123" not in echo.get("path", ""):
        problems.append(f"query 没到上游：{echo.get('path')}")
    if echo.get("host") != "github.com":
        problems.append(f"上游 Host 不对（发出去的是 {echo.get('host')}）")
    if echo.get("probe") != "contract":
        problems.append(f"客户端自带的 X-Client-Probe 没透传：{echo.get('probe')}")

    redirect = data["redirect"]
    expected = "/https://github.com/octocat/Hello-World/raw/master/README"
    if redirect["status"] != 302:
        problems.append(f"302 状态码 {redirect['status']}")
    if redirect["location"] != expected:
        problems.append(f"Location 没改写成相对代理路径：{redirect['location']!r}")

    if data["invalid"] != 403:
        problems.append(f"非法路径返回 {data['invalid']}，期望 403")
    if data["favicon"] != 200:
        problems.append(f"favicon 返回 {data['favicon']}，期望 200")

    detail = (f"透传 404/body/上游头 ok={not problems}；"
              f"echo={echo}；Location={redirect['location']!r}；"
              f"透传响应头={passthrough.get('headers')}；"
              f"重定向响应头={redirect.get('headers')}；"
              f"非法路径={data['invalid']}、favicon={data['favicon']}")
    return not problems, detail + ("；问题：" + "；".join(problems) if problems else "")



ASGI_START = (
    "cd /app && nohup python3 -m uvicorn asgi:app --host 127.0.0.1 --port 8081 "
    ">/tmp/asgi.log 2>&1 & sleep 6; python3 -c \"import urllib.request;"
    "print(urllib.request.urlopen('http://127.0.0.1:8081/',timeout=10).status)\""
)


def check_c4():
    """ASGI 版（uvicorn + Starlette + httpx）跑同一套接口断言。

    不经过 nginx：直接打 uvicorn，目的是「换框架语义没变」；部署切换（nginx
    proxy_pass）是下一步。
    """
    started = run(["docker", "exec", NAME, "sh", "-c", ASGI_START], timeout=120)
    if started.returncode != 0 or started.stdout.strip() != "200":
        return False, f"uvicorn 没起来：{started.stdout.strip()[:100]} {started.stderr.strip()[:300]}"
    try:
        return check_c0(base="http://127.0.0.1:8081")
    finally:
        run(["docker", "exec", NAME, "sh", "-c",
             "pkill -f 'uvicorn asgi:app --host 127.0.0.1 --port 8081' || true"], timeout=60)


def check_c5():
    """T5 / G5：826MB 级响应下，uvicorn 的 RSS 与 fd 不随 body 增长。"""
    result = run(["docker", "exec", NAME, "python3", "/fixtures/memory_probe.py"], timeout=900)
    if result.returncode != 0:
        return False, f"memory_probe 失败：{result.stderr.strip()[:300]}"
    try:
        data = json.loads(result.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return False, f"memory_probe 输出不是 JSON：{result.stdout[:200]}"
    problems = []
    if data.get("error"):
        problems.append(f"大响应请求失败：{data['error']}")
    if data.get("status") != 200:
        problems.append(f"大响应状态码 {data.get('status')}")
    if data.get("bytes") != BIG_BYTES:
        problems.append(f"只收到 {data.get('bytes')} 字节，期望 {BIG_BYTES}")
    rss_delta = data.get("peak_rss_kb", 0) - data.get("baseline_rss_kb", 0)
    if rss_delta > 128 * 1024:
        problems.append(f"RSS 增量 {rss_delta / 1024:.1f}MB > 128MB（body {BIG_BYTES / 1024 / 1024:.0f}MB）")
    fd_delta = data.get("peak_fd", 0) - data.get("baseline_fd", 0)
    if fd_delta > 64:
        problems.append(f"fd 增量 {fd_delta} > 64")
    detail = (f"{BIG_BYTES / 1024 / 1024:.0f}MB 响应，{data.get('elapsed')}s；"
              f"RSS {data.get('baseline_rss_kb', 0) / 1024:.1f}→{data.get('peak_rss_kb', 0) / 1024:.1f}MB；"
              f"fd {data.get('baseline_fd')}→{data.get('peak_fd')}")
    return not problems, detail + ("；问题：" + "；".join(problems) if problems else "")


def check_c6():
    """T4 / §4.1：上游涓流（每 30s 1 字节），读超时抓不到，必须靠速率下限中断。"""
    script = (
        "import json,time,urllib.request\n"
        "url='http://127.0.0.1:80/github.com/octocat/Hello-World/archive/trickle'\n"
        "out={}\n"
        "t0=time.monotonic()\n"
        "try:\n"
        "    r=urllib.request.urlopen(url,timeout=180)\n"
        "    out['status']=r.getcode()\n"
        "    try:\n"
        "        data=r.read(); out['bytes']=len(data); out['error']=None\n"
        "    except Exception as e:\n"
        "        out['bytes']=0; out['error']=type(e).__name__\n"
        "except Exception as e:\n"
        "    out['status']=None; out['bytes']=0; out['error']=type(e).__name__\n"
        "out['elapsed']=time.monotonic()-t0\n"
        "t1=time.monotonic()\n"
        "try:\n"
        "    u=urllib.request.urlopen('http://127.0.0.1:80/',timeout=10)\n"
        "    out['probe']=u.getcode()\n"
        "except Exception as e:\n"
        "    out['probe']=type(e).__name__\n"
        "out['probe_elapsed']=time.monotonic()-t1\n"
        "print(json.dumps(out))\n"
    )
    result = exec_in_container(script, timeout=180)
    if result.returncode != 0:
        return False, f"涓流请求失败：{result.stderr.strip()[:200]}"
    data = json.loads(result.stdout.strip())
    problems = []
    elapsed = data.get("elapsed", 999)
    if elapsed > 120:
        problems.append(f"涓流请求 {elapsed:.1f}s 才结束，超过 120s")
    if data.get("probe") != 200:
        problems.append(f"中断后后续请求失败：{data.get('probe')}")
    detail = (f"涓流 {elapsed:.1f}s 被中断（error={data.get('error')}，status={data.get('status')}），"
              f"后续请求 {data.get('probe')} 耗时 {data.get('probe_elapsed', 0):.2f}s")
    return not problems, detail + ("；问题：" + "；".join(problems) if problems else "")



def check_c7():
    """S4：以 200 QPS 持续 60 秒（共 12000 个请求），不出现 502/500/504。"""
    url = "http://127.0.0.1:80/github.com/octocat/Hello-World/archive/fast"
    result = run(
        ["docker", "exec", NAME, "python3", "/fixtures/qps.py", url,
         str(SUSTAINED_QPS), str(SUSTAINED_SECONDS), "20"],
        timeout=SUSTAINED_SECONDS + 120,
    )
    if result.returncode != 0:
        return False, f"QPS 压测失败：{result.stderr.strip()[:200]}"
    try:
        data = json.loads(result.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return False, f"qps.py 输出不是 JSON：{result.stdout[:200]}"
    expected = SUSTAINED_QPS * SUSTAINED_SECONDS
    counts = data.get("counts", {})
    problems = []
    if data.get("total") != expected:
        problems.append(f"发出 {data.get('total')} 个请求，期望 {expected}")
    for code in ("502", "500", "504", "503"):
        if counts.get(code):
            problems.append(f"出现 {counts[code]} 个 {code}")
    non_http = {k: v for k, v in counts.items() if not k.isdigit()}
    if non_http:
        problems.append(f"有请求没拿到 HTTP 响应：{non_http}")
    elapsed = data.get("elapsed", 0)
    if elapsed > SUSTAINED_SECONDS * 1.5:
        problems.append(f"耗时 {elapsed}s 超过 {SUSTAINED_SECONDS * 1.5:.0f}s")
    achieved = expected / elapsed if elapsed else 0
    if achieved < SUSTAINED_QPS * 0.95:
        problems.append(f"实际吞吐 {achieved:.1f} QPS < 目标的 95%")
    detail = (f"{data.get('total')} 个请求 / {SUSTAINED_SECONDS}s（目标 {SUSTAINED_QPS} QPS）→ "
              f"{counts}，耗时 {elapsed}s，实际 {achieved:.1f} QPS")
    return not problems, detail + ("；问题：" + "；".join(problems) if problems else "")


def check_c1():
    """上游 404 + 大响应头 → 客户端必须拿到 404。"""
    script = (
        "import json,urllib.request,urllib.error\n"
        "url='http://127.0.0.1:80/github.com/octocat/Hello-World/archive/master.zip'\n"
        "try:\n"
        "    r=urllib.request.urlopen(url,timeout=15); status=r.status; n=len(r.headers)\n"
        "except urllib.error.HTTPError as e:\n"
        "    status=e.code; n=len(e.headers)\n"
        "print(json.dumps({'status':status,'headers':n}))\n"
    )
    result = exec_in_container(script)
    if result.returncode != 0:
        return False, f"请求失败：{result.stderr.strip()[:200]}"
    data = json.loads(result.stdout.strip())
    ok = data["status"] == 404
    return ok, f"客户端状态码={data['status']}（期望 404），上游响应头 {data['headers']} 个"


def check_c3(client_timeout=None):
    """spec：5 分钟内无 502/500/504；10 分钟内 2000 个全部消化完。"""
    url = "http://127.0.0.1:80/https://raw.githubusercontent.com/octocat/Hello-World/master/README"
    timeout = client_timeout or CLIENT_TIMEOUT
    result = run(["docker", "exec", NAME, "python3", "/fixtures/burst.py",
                  url, str(BURST), str(timeout)],
                 timeout=(CONSUME_WINDOW + 180) if not client_timeout else client_timeout + 120)
    if result.returncode != 0:
        return False, f"突发失败：{result.stderr.strip()[:200]}"
    data = json.loads(result.stdout.strip())
    counts = data["counts"]

    error_log = LOGS / "error.log"
    log_text = error_log.read_text(encoding="utf-8", errors="replace") if error_log.exists() else ""
    refused = log_text.count("Resource temporarily unavailable")
    too_many_files = (log_text.count("too many open files")
                      + log_text.count("worker_connections are not enough"))

    problems = []
    for code in ("502", "500", "504"):
        if counts.get(code):
            problems.append(f"出现 {counts[code]} 个 {code}")
    non_http = {k: v for k, v in counts.items() if not k.isdigit()}
    if non_http:
        problems.append(f"有请求没拿到 HTTP 响应（没消化完）：{non_http}")
    elapsed = data.get("elapsed", 0)
    if elapsed > CONSUME_WINDOW:
        problems.append(f"消化耗时 {elapsed}s 超过 {CONSUME_WINDOW}s")

    # 模型预测 vs 实测：模型是「批数 × 上游耗时」。
    #   - 批数 > 1 时请求要排队，实测应当接近 批数 × 上游耗时，偏差大说明模型或配置有问题；
    #   - 批数 == 1（槽位 ≥ 并发数）时没有排队，模型预测退化成「一个上游耗时」，
    #     实测必然多出建连与调度开销——这时只查「不小于上游耗时」这条下界，
    #     不把 overhead 当成模型错误。
    slots = int(PROD_ENV["GH_PROXY_MAX_INFLIGHT"])
    batches = -(-BURST // slots)
    predicted = batches * ORIGIN_DELAY
    if batches > 1:
        deviation = abs(elapsed - predicted) / predicted if predicted else 0
        if deviation > TOLERANCE:
            problems.append(f"实测 {elapsed}s 与模型预测 {predicted}s 偏差 "
                            f"{deviation:.1%} > {TOLERANCE:.0%}")
    else:
        deviation = 0
        if elapsed < ORIGIN_DELAY:
            problems.append(f"实测 {elapsed}s 小于上游耗时 {ORIGIN_DELAY}s，排空不可能是真的")
    if refused:
        problems.append(f"nginx 日志有 {refused} 次队列满拒绝（failed (11)）")
    if too_many_files:
        problems.append(f"nginx 日志有 {too_many_files} 次 fd/连接槽位耗尽")
    detail = (f"突发 {data['total']} 并发、上游每请求 {ORIGIN_DELAY}s → {counts}，"
              f"耗时 {elapsed}s（模型预测 {predicted}s，偏差 {deviation:.1%}）；"
              f"nginx 日志：failed(11)={refused}、too many open files={too_many_files}")
    return not problems, detail + ("；问题：" + "；".join(problems) if problems else "")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", default="", help="现成镜像；留空则 docker build 本仓库")
    parser.add_argument("--keep", action="store_true", help="失败时保留容器")
    parser.add_argument("--negative-control", choices=NEGATIVE_CONTROLS, default="",
                        help="反向对照：故意改坏一处配置，C3 必须红；不红说明这条测试无效")
    args = parser.parse_args()

    if not shutil.which("docker"):
        print("需要 docker")
        return 1

    image = args.image
    if not image:
        image = "gh-proxy:ci"
        print("构建镜像 …")
        build = run(["docker", "build", "-t", image, str(REPO)])
        if build.returncode != 0:
            print(build.stdout[-800:], build.stderr[-800:])
            return 1

    certs = certs_dir()
    LOGS.mkdir(parents=True, exist_ok=True)
    fixtures, nofile = FIXTURES, "16384"
    sysctls = {}
    if args.negative_control:
        fixtures = broken_fixtures(args.negative_control, certs)
        if args.negative_control == "somaxconn":
            sysctls = {"net.core.somaxconn": str(NEGATIVE_SOMAXCONN)}
    try:
        make_certs(certs)
        cid = start_container(image, certs, LOGS, fixtures=fixtures,
                              nofile=nofile, sysctls=sysctls)
        print(f"容器 {cid} 已起，镜像 {image}，env {PROD_ENV}，sysctl {sysctls}")
        mounted = run(["docker", "exec", NAME, "sh", "-c",
                       "ls /certs/ca.pem /certs/server.pem /fixtures/origin.py"])
        if mounted.returncode != 0:
            print("挂载没进容器：", mounted.stderr.strip()[:300])
            return 1
        if not wait_ready():
            return 1
        failures = []
        checks = (("C0 接口约定（nginx → uvicorn）", check_c0),
                  ("C4 接口约定（直连 uvicorn）", check_c4),
                  ("C1 大响应头不吞状态码", check_c1),
                  ("C5 826MB 响应：RSS 与 fd 不随 body 增长（G5/T5）", check_c5),
                  ("C6 涓流：速率下限中断并归还槽位（§4.1/T4）", check_c6),
                  ("C7 持续 200 QPS 60s（S4）", check_c7),
                  (f"C3 {BURST} 并发：5min 无 502/500/504，10min 全部消化", check_c3))
        if args.negative_control:
            checks = tuple(item for item in checks if item[0].startswith("C3 "))
        for name, check in checks:
            ok, detail = check()
            print(f"  {'OK ' if ok else 'FAIL'} {name}：{detail}")
            if not ok:
                failures.append(name)
        if args.negative_control:
            if failures:
                print(f"NEGATIVE_CONTROL: {args.negative_control} 如期变红 → 这条测试有效")
                return 0
            print(f"NEGATIVE_CONTROL: {args.negative_control} 改坏后仍然全绿 → "
                  f"这条测试无效，不能当证据用")
            return 1
        if failures:
            print("CONTAINER_RESULT: violation → " + "；".join(failures))
            return 1
        print("CONTAINER_RESULT: pass")
        return 0
    finally:
        if not args.keep:
            run(["docker", "rm", "-f", NAME])
        shutil.rmtree(certs, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
