#!/bin/sh
# 演示容器入口：先准备演示数据，再启动服务。
set -e
(cd agent && python -m demo.setup)
echo "翼枢 WingDesk 演示模式启动中，就绪后打开 http://localhost:${WINGDESK_PORT:-8080}"
exec uvicorn app_main:app --app-dir app --host 0.0.0.0 --port 5000 --no-access-log
