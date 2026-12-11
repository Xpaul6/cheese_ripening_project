#!/bin/sh
# Контейнерный запуск ML: если модели нет — сгенерировать синтетику и обучить.
set -eu

MODEL_DIR="${ML_MODEL_DIR:-/app/ml/artifacts/runtime}"

if [ ! -f "$MODEL_DIR/models.joblib" ]; then
    echo "[ml] модель не найдена в $MODEL_DIR — генерирую синтетику и обучаю…"
    # train.py создаёт каталог сам и падает, если он уже существует.
    rm -rf "$MODEL_DIR"
    mkdir -p "$(dirname "$MODEL_DIR")"
    python -m emulator.generator \
        --output /app/data/batches.csv \
        --snapshot-output /app/data/current.csv
    python -m ml.train --data /app/data/batches.csv --output "$MODEL_DIR"
else
    echo "[ml] используется готовая модель из $MODEL_DIR"
fi

echo "[ml] запуск сервиса на порту ${ML_INTERNAL_PORT:-8001}…"
exec uvicorn ml.serve.app:app \
    --host 0.0.0.0 \
    --port "${ML_INTERNAL_PORT:-8001}" \
    --proxy-headers
