# 基础镜像可用 --build-arg BASE_IMAGE 换成镜像源（CI 走 m.docker.cn，gy-006 到 docker.io 不通）；
# 默认值保持不变以便本地与上游构建不受影响。
ARG BASE_IMAGE=guysoft/uwsgi-nginx:python3.7
FROM ${BASE_IMAGE}

LABEL maintainer="hunshcn <hunsh.cn@gmail.com>"

RUN pip install flask requests starlette httpx uvicorn

COPY ./app /app
WORKDIR /app

# Make /app/* available to be imported by Python globally to better support several use cases like Alembic migrations.
ENV PYTHONPATH=/app

# Move the base entrypoint to reuse it。
# 老底座（guysoft）把逻辑放在 /entrypoint.sh；新底座（tiangolo python3.12）已经
# 拆成 /entrypoint.sh（薄包装）+ /uwsgi-nginx-entrypoint.sh（真实逻辑）。
# 后者存在时不能再 mv，否则会把真实逻辑覆盖成自我调用，容器启动即 fork 递归。
RUN if [ ! -f /uwsgi-nginx-entrypoint.sh ]; then mv /entrypoint.sh /uwsgi-nginx-entrypoint.sh; fi
# Copy the entrypoint that will generate Nginx additional configs
COPY entrypoint.sh /entrypoint.sh
COPY start.sh /start.sh
RUN chmod +x /entrypoint.sh /start.sh

ENTRYPOINT ["/entrypoint.sh"]

# 回源已改成 ASGI（uvicorn）：不再用父镜像的 supervisord + uWSGI。
# /start.sh 起 nginx，然后 exec uvicorn asgi:app。

EXPOSE 80

CMD ["/start.sh"]
