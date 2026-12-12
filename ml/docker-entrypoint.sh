#!/bin/sh
# Контейнерный запуск ML: если модели нет — сгенерировать синтетику и обучить.
set -eu

MODEL_DIR="${ML_MODEL_DIR:-/app/ml/artifacts/runtime}"
MODE="${ML_ARTIFACT_MODE:-demo}"

case "$MODE" in
    approved) python -m ml.artifact_manifest verify "$MODEL_DIR" ;;
    demo) ;;
    *) echo "Unknown ML_ARTIFACT_MODE: $MODE" >&2; exit 1 ;;
esac

if [ "$MODE" = demo ] && [ ! -f "$MODEL_DIR/models.joblib" ]; then
    echo "[ml] модель не найдена в $MODEL_DIR — генерирую синтетику и обучаю…"
    # train.py создаёт каталог сам и падает, если он уже существует.
    mkdir -p "$(dirname "$MODEL_DIR")"
    WORK_DIR="$(mktemp -d "$(dirname "$MODEL_DIR")/.training.XXXXXX")"
    python -m emulator.generator \
        --output /app/data/batches.csv \
        --snapshot-output /app/data/current.csv
    python -m ml.train --data /app/data/batches.csv --output "$WORK_DIR/package"
    mkdir -p "$MODEL_DIR"
    mv "$WORK_DIR/package/models.joblib" "$MODEL_DIR/models.joblib"
    mv "$WORK_DIR/package/model_info.json" "$MODEL_DIR/model_info.json"
else
    echo "[ml] используется готовая модель из $MODEL_DIR"
fi

echo "[ml] запуск сервиса на порту ${ML_INTERNAL_PORT:-8001}…"
exec uvicorn ml.serve.app:app \
    --host 0.0.0.0 \
    --port "${ML_INTERNAL_PORT:-8001}" \
    --proxy-headers
