# 一键演示镜像：构建前端，并由后端在同一个端口提供网页和接口。
# 国内网络较慢时可以换源，见 README 的「一键演示」。

FROM node:22-alpine AS web
ARG NPM_REGISTRY=https://registry.npmjs.org
WORKDIR /web
COPY front/web/package.json front/web/package-lock.json ./
RUN npm ci --registry="$NPM_REGISTRY" --no-audit --no-fund
COPY front/web/ ./
RUN npm run build

FROM python:3.11-slim
ARG PIP_INDEX_URL=https://pypi.org/simple
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv/wingdesk
COPY deploy/demo/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --index-url "$PIP_INDEX_URL" -r /tmp/requirements.txt
COPY agent/ agent/
COPY app/ app/
COPY data/airline/ data/airline/
COPY deploy/demo/start.sh deploy/demo/start.sh
COPY --from=web /web/dist front/web/dist
# COPY 会保留本机的文件权限。只有本人可读的文件要放开，否则下面的普通用户读不到。
RUN chmod -R a+rX agent app data deploy front
RUN useradd --create-home wingdesk && mkdir -p data/runtime && chown wingdesk data/runtime
USER wingdesk
EXPOSE 5000
CMD ["sh", "deploy/demo/start.sh"]
