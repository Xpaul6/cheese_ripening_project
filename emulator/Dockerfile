FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY emulator/requirements.txt emulator/requirements.txt
RUN pip install --no-cache-dir -r emulator/requirements.txt

COPY emulator emulator

EXPOSE 8002

CMD ["uvicorn", "emulator.emulator:app", "--host", "0.0.0.0", "--port", "8002"]
