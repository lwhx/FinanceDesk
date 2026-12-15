FROM --platform=$BUILDPLATFORM node:22-alpine@sha256:2dcba0c1231f6aeb65339ab6c76a46f4c1e5f697de5a48243abdcbf50edbc498 AS web
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 FINANCEDESK_DB=/data/financedesk.sqlite3 FINANCEDESK_STATIC=/app/frontend/dist
WORKDIR /app
COPY backend/requirements.txt backend/requirements.lock.txt /tmp/
RUN pip install --disable-pip-version-check --no-cache-dir --no-compile --only-binary=:all: -r /tmp/requirements.txt -r /tmp/requirements.lock.txt && pip check && useradd --uid 10001 --no-log-init --create-home --shell /usr/sbin/nologin financedesk && mkdir -p /data /backups /run/bridge && chown -R 10001:10001 /data /backups /run/bridge
COPY backend/ backend/
COPY mcp_server/ mcp_server/
COPY migrations/ migrations/
COPY alembic.ini ./
COPY --from=web /build/dist frontend/dist
USER 10001:10001
EXPOSE 8000 8001
CMD ["sh","-ec","for d in /data /backups /run/bridge; do if [ ! -w \"$d\" ]; then echo \"ERROR: $d is not writable by uid $(id -u):$(id -g). Run scripts/init_dirs.sh or chown 10001:10001 ./data ./backups ./mcp_bridge on the host.\" >&2; exit 1; fi; done; alembic upgrade head && exec uvicorn backend.main:create_app --factory --host 0.0.0.0 --port 8000 --no-access-log"]
