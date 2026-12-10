# Инфраструктура и запуск

Всё, что нужно, чтобы поднять прототип локально. Платные облачные сервисы не
используются (ограничение бюджета ТЗ).

## Состав стека

| Сервис | Образ | Порт | Назначение |
|--------|-------|------|------------|
| `db` | `postgres:16-alpine` | 5432 | хранилище, роль `cheese_readonly` для ML |
| `backend` | `backend/Dockerfile` | 8000 | API, правила, миграции Alembic при старте |
| `ml` | `ml/Dockerfile` | 8001 | прогноз готовности и риска |
| `emulator` | `emulator/Dockerfile` | 8002 | датчики, модельные часы, панель камер |

Frontend пока отсутствует: роль дашборда выполняет панель эмулятора на 8002.

## Запуск

```bash
cp .env.example .env
make up          # или: docker compose -f infra/docker-compose.yml up --build
```

`make up` собирает образы и ждёт готовности всех сервисов (`--wait`).

Порядок старта обеспечивают healthcheck'и и `depends_on`:

```
db (healthy) ──► backend (healthy) ──► emulator
db (healthy) ──► ml
```

- **backend** ждёт PostgreSQL, применяет `alembic upgrade head`, затем поднимает
  uvicorn.
- **emulator** стартует только после здорового backend и сразу начинает слать
  показания.
- **ml** при первом запуске сам генерирует синтетику и обучает модель
  (1–2 минуты), затем поднимает HTTP-сервис. Модель хранится в volume
  `cheese_ml_models` и переживает пересоздание контейнера.

Проверка: `make ps` — все четыре сервиса в состоянии `healthy`.

## Тома

| Volume | Что хранит |
|--------|------------|
| `cheese_pgdata` | данные PostgreSQL |
| `cheese_ml_models` | обученная модель (иначе ML переобучается при старте) |

## Остановка

```bash
make down                # остановить, данные сохранить
docker compose -f infra/docker-compose.yml down -v   # удалить и данные, и модель
```

## Частые проблемы

- **Порт занят** — задайте другой в `.env` (`POSTGRES_PORT`, `BACKEND_PORT`,
  `ML_PORT`, `EMULATOR_PORT`); внутри сети compose адреса не меняются.
- **ML отвечает 503 на `/health`** — это нормально до первого батча показаний:
  сервису нужны модельные часы и витрина признаков. Панель и backend при этом
  работают, прогноз появится после первых суток партии.
- **Старый volume без роли `cheese_readonly`** — пересоздайте данные:
  `docker compose -f infra/docker-compose.yml down -v && make up`.
