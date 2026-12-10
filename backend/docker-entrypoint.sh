#!/bin/sh
# Контейнерный запуск backend: дождаться БД, применить миграции, поднять API.
set -eu

echo "[backend] ожидание PostgreSQL…"
python - <<'PY'
import os
import sys
import time

import psycopg

url = os.environ.get("DATABASE_URL", "")
if not url:
    sys.exit("DATABASE_URL не задан")

dsn = url.replace("postgresql+psycopg://", "postgresql://")
deadline = time.monotonic() + 60
while time.monotonic() < deadline:
    try:
        with psycopg.connect(dsn, connect_timeout=3):
            break
    except psycopg.OperationalError:
        time.sleep(1)
else:
    sys.exit("PostgreSQL не ответил за 60 секунд")
PY

echo "[backend] применение миграций…"
alembic -c /app/backend/alembic.ini upgrade head

echo "[backend] запуск API на порту ${BACKEND_INTERNAL_PORT:-8000}…"
exec uvicorn backend.app.main:app \
    --host 0.0.0.0 \
    --port "${BACKEND_INTERNAL_PORT:-8000}" \
    --proxy-headers
