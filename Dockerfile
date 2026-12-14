FROM node:22-alpine AS web
WORKDIR /build
COPY frontend/package.json ./
RUN npm install --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 FINANCEDESK_DB=/data/financedesk.sqlite3 FINANCEDESK_STATIC=/app/frontend/dist
WORKDIR /app
COPY backend/requirements.txt backend/requirements.lock.txt /tmp/
RUN pip install --no-cache-dir --only-binary=:all: -r /tmp/requirements.txt -r /tmp/requirements.lock.txt && pip check && useradd --uid 10001 --no-log-init --create-home --shell /usr/sbin/nologin financedesk && mkdir -p /data /backups && chown -R 10001:10001 /data /backups
COPY backend/ backend/
COPY mcp_server/ mcp_server/
COPY migrations/ migrations/
COPY alembic.ini ./
COPY --from=web /build/dist frontend/dist
USER 10001:10001
EXPOSE 8000 8001
CMD ["sh","-c","alembic upgrade head && exec uvicorn backend.main:create_app --factory --host 0.0.0.0 --port 8000 --no-access-log"]
