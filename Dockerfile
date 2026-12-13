FROM node:24-bookworm-slim AS frontend
WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci
COPY src ./src
COPY scripts ./scripts
COPY web ./web
RUN npm run build
FROM python:3.12-slim
ARG TARGETARCH
ARG KEPUBIFY_VERSION=v5.1.0
WORKDIR /app
ENV PYTHONUNBUFFERED=1 DATA_DIR=/data
RUN set -eux; \
    case "${TARGETARCH:-amd64}" in \
      amd64) KEPUBIFY_ARCH="linux-64bit" ;; \
      arm64) KEPUBIFY_ARCH="linux-arm64" ;; \
      arm)   KEPUBIFY_ARCH="linux-arm" ;; \
      *)     KEPUBIFY_ARCH="linux-64bit" ;; \
    esac; \
    python -c "import urllib.request; urllib.request.urlretrieve('https://github.com/pgaskin/kepubify/releases/download/${KEPUBIFY_VERSION}/kepubify-${KEPUBIFY_ARCH}', '/usr/local/bin/kepubify')"; \
    chmod +x /usr/local/bin/kepubify
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY server.py manage.py kobo_eink.py kobo_ui.py ./
COPY --from=frontend /build/dist ./dist
EXPOSE 8765
CMD ["gunicorn", "--bind", "0.0.0.0:8765", "--workers", "1", "--threads", "4", "--timeout", "180", "--access-logfile", "-", "server:app"]
