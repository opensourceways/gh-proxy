#!/bin/sh
# gh-proxy 启动脚本：nginx 在前，uvicorn 跑 ASGI 应用。
# 与旧底座的区别：不再用 supervisord 拉 uWSGI（那是同步 WSGI 服务器）。
set -e

nginx -g 'daemon on;'

exec uvicorn asgi:app --host 127.0.0.1 --port 8000 --workers 1 --backlog 2048
