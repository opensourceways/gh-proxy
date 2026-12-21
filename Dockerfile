# 基础镜像可用 --build-arg BASE_IMAGE 换成镜像源（CI 走 m.docker.cn，gy-006 到 docker.io 不通）。
# 默认与 CI build-image 一致：tiangolo/uwsgi-nginx-flask:python3.12（生产镜像即此底座）。
# 老底座 guysoft/uwsgi-nginx:python3.7 已 EOL，不再支持；requirements.txt 只锁 py3.12 这一组。
ARG BASE_IMAGE=tiangolo/uwsgi-nginx-flask:python3.12
FROM ${BASE_IMAGE}

LABEL maintainer="hunshcn <hunsh.cn@gmail.com>"

# 注意：app/main.py 的分阶段耗时（O3）依赖两处公开接口：
#   requests.HTTPAdapter.init_poolmanager 把 ssl_context 交给 urllib3；
#   urllib3 握手时调用 ssl.SSLContext.wrap_socket，_TimedSSLContext 在这里打点。
# 不替换 requests / urllib3 的任何类。进程启动后首次 https 回源会自检：握手不再经过
# wrap_socket 时自动降级（phases 只剩 ttfb_ms/transfer_ms，error_stage 记 unknown），
# 并在 stderr 告警一次。升级 flask/requests/urllib3 后请跑 tests/test_observability.py，
# 确认真实握手用例仍能拆出 connect_ms / tls_ms。
# 依赖版本锁定在 requirements.txt（与生产镜像一致的 py3.12 组合）。
COPY requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt

COPY ./app /app
WORKDIR /app

# Make /app/* available to be imported by Python globally to better support several use cases like Alembic migrations.
ENV PYTHONPATH=/app

# Move the base entrypoint to reuse it。
# 默认底座（tiangolo python3.12）已把逻辑拆成 /entrypoint.sh（薄包装）+ /uwsgi-nginx-entrypoint.sh（真实逻辑），
# 无需处理；若用 --build-arg 换回老底座（guysoft，逻辑都在 /entrypoint.sh），才把它挪过去。
# /uwsgi-nginx-entrypoint.sh 已存在时不能再 mv，否则会把真实逻辑覆盖成自我调用，容器启动即 fork 递归。
RUN if [ ! -f /uwsgi-nginx-entrypoint.sh ]; then mv /entrypoint.sh /uwsgi-nginx-entrypoint.sh; fi
# Copy the entrypoint that will generate Nginx additional configs
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

ENTRYPOINT ["/entrypoint.sh"]

# Run the start script provided by the parent image tiangolo/uwsgi-nginx.
# It will check for an /app/prestart.sh script (e.g. for migrations)
# And then will start Supervisor, which in turn will start Nginx and uWSGI

EXPOSE 80

CMD ["/start.sh"]
