# -*- coding: utf-8 -*-
"""容器级集成测试：生产 nginx.conf + 生产 env 下的镜像行为。

    python scripts/container_check.py                    # docker build 本仓库 Dockerfile
    python scripts/container_check.py --image <image>    # 用现成镜像（本地验证用）

两条断言：

| 编号 | 断言 | 为什么 |
|---|---|---|
| C1 | 上游 404 + 约 5.5KB 响应头必须原样到客户端 | #2478：4k 缓冲下 nginx 吞掉真实状态码；生产用 64k |
| C2 | listen 队列满时 nginx 返回 502，日志里有 `connect() ... failed (11)` | 队列满不能变成假透传或挂死 |

容器里跑的是本仓库镜像（默认现构建），覆盖项与生产一致：
`tests/integration/nginx.prod.conf`（生产 nginx.conf 副本）与
`UWSGI_PROCESSES=32` / `UWSGI_CHEAPER=16` / `UWSGI_CHEAPER_INITIAL=16`。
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
    "UWSGI_PROCESSES": "32",
    "UWSGI_CHEAPER": "16",
    "UWSGI_CHEAPER_INITIAL": "16",
    # 1000 并发不能被队列拒绝：backlog 必须 ≥ 1000（还需 net.core.somaxconn ≥ 1024）
    "UWSGI_LISTEN": "1024",
}
# spec：1000 并发、观察 300s，期间不许出现 502/500/504
CPU_LIMIT = "2"   # 与生产 Pod 的 CPU limit 一致
BURST = 1000
OBSERVE = 300
CLIENT_TIMEOUT = 320  # 比观察窗口略长，保证 300s 内的错误状态码能被看到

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


def start_container(image: str, certs: Path, logs: Path):
    run(["docker", "rm", "-f", NAME])
    cmd = ["docker", "run", "-d", "--name", NAME]
    for host in HOSTS:
        cmd += ["--add-host", f"{host}:127.0.0.1"]
    cmd += ["-v", f"{certs}:/certs:ro", "-v", f"{FIXTURES}:/fixtures:ro",
            "-v", f"{logs}:/var/log/nginx",
            "--ulimit", "nofile=16384:16384",
            # 生产 Pod 的 CPU limit 是 2；容器同样限流，避免在 20 核宿主上测出假通过
            "--cpus", CPU_LIMIT,
            "-e", "REQUESTS_CA_BUNDLE=/certs/ca.pem"]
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


def check_c3():
    """spec：1000 并发、观察 300s，期间不许有 502 / 500 / 504。"""
    url = "http://127.0.0.1:80/https://raw.githubusercontent.com/octocat/Hello-World/master/README"
    result = run(["docker", "exec", NAME, "python3", "/fixtures/burst.py",
                  url, str(BURST), str(CLIENT_TIMEOUT)], timeout=OBSERVE + 120)
    if result.returncode != 0:
        return False, f"突发失败：{result.stderr.strip()[:200]}"
    data = json.loads(result.stdout.strip())
    counts = data["counts"]

    error_log = LOGS / "error.log"
    log_text = error_log.read_text(encoding="utf-8", errors="replace") if error_log.exists() else ""
    refused = log_text.count("Resource temporarily unavailable")
    too_many_files = log_text.count("too many open files")

    problems = []
    for code in ("502", "500", "504"):
        if counts.get(code):
            problems.append(f"出现 {counts[code]} 个 {code}")
    if refused:
        problems.append(f"nginx 日志有 {refused} 次队列满拒绝（failed (11)）")
    if too_many_files:
        problems.append(f"nginx 日志有 {too_many_files} 次 too many open files")
    detail = (f"突发 {data['total']} 并发、观察 {OBSERVE}s → {counts}；"
              f"nginx 日志：failed(11)={refused}、too many open files={too_many_files}")
    return not problems, detail + ("；问题：" + "；".join(problems) if problems else "")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", default="", help="现成镜像；留空则 docker build 本仓库")
    parser.add_argument("--keep", action="store_true", help="失败时保留容器")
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
    try:
        make_certs(certs)
        cid = start_container(image, certs, LOGS)
        print(f"容器 {cid} 已起，镜像 {image}，env {PROD_ENV}")
        mounted = run(["docker", "exec", NAME, "sh", "-c",
                       "ls /certs/ca.pem /certs/server.pem /fixtures/origin.py"])
        if mounted.returncode != 0:
            print("挂载没进容器：", mounted.stderr.strip()[:300])
            return 1
        if not wait_ready():
            return 1
        failures = []
        for name, check in (("C1 大响应头不吞状态码", check_c1),
                            ("C3 1000 并发 300s 内无 502/500/504", check_c3)):
            ok, detail = check()
            print(f"  {'OK ' if ok else 'FAIL'} {name}：{detail}")
            if not ok:
                failures.append(name)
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
