# Backend API

Единый писатель в БД. Принимает показания от эмулятора, считает правила оповещений и команды оборудованию, отдаёт REST + SSE для дашборда.

## Рабочий срез

Доступны `GET /health`, `POST /api/v1/ingest`, `GET /api/v1/cameras` и
`GET /api/v1/alerts` и `GET /api/v1/model-clock`. По открытой камере
доступны `GET /api/v1/cameras/{camera_id}/readings` и
`GET /api/v1/cameras/{camera_id}/commands`. Начальная миграция создаёт три камеры с режимами из
ТЗ. Показания, состояние правил и журнал оповещений сохраняются в PostgreSQL.
Для FR-10 действия `ack`, `comments` и `close` доступны под
`POST /api/v1/alerts/{alert_id}/…`. Поле `ended_at` показывает восстановление
режима, а `status` отражает работу оператора. Комментарии хранятся по порядку
добавления, в `comment` возвращается последний.

Из корня репозитория:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r backend/requirements-dev.txt -r emulator/requirements-dev.txt
make up
alembic -c backend/alembic.ini upgrade head
uvicorn backend.app.main:app --port 8000
```

Переменная `DATABASE_URL` берётся из окружения или корневого файла `.env`.
Дождитесь, пока PostgreSQL начнёт принимать подключения, перед миграцией.
Для передачи команд backend использует `EMULATOR_URL`. При стандартном
запуске это `http://localhost:8002`. Если эмулятор недоступен, события остаются
в PostgreSQL и повторяются при следующем батче.
Swagger доступен на `http://localhost:8000/docs`. Пример батча в
[контракте приёма](../docs/api/ingest.md) можно отправить через Swagger.
Для нового прогона на той же БД подавайте возрастающие модельные даты.

```bash
make lint
make test
```

Тесты применяют и откатывают миграции в отдельной временной схеме PostgreSQL.
При необходимости укажите другую БД через `TEST_DATABASE_URL`. Сценарии
проверяются батчами с фиксированным модельным временем из `tests/fixtures/`.

Backend отдаёт SSE в `GET /api/v1/stream` и следит за полным прекращением
батчей. При потере всех датчиков модельные часы продвигаются от последнего
принятого батча с ускорением из `EMULATOR_SECONDS_PER_MODEL_HOUR`. Прогноз,
контрольная масса, задачи ухода и сводка относятся к следующим сценариям ТЗ.

Карточка партии считает возраст по модельному времени. Для учебного
прототипа границы периодов приняты за 16 и 46 суток. Время вне режима
считается по минутам пригодных измерений за период выдержки. Пропуски и
аномалии исключаются, а температура и влажность в одной минуте считаются
один раз. Для сценария 7 используется `make demo-seed`.

## Стек

- Python 3.12
- FastAPI + Uvicorn
- Pydantic v2
- SQLAlchemy 2.0 + Alembic, psycopg
- APScheduler (суточные агрегаты, пересчёт прогноза, задачи ухода)
- FastAPI StreamingResponse для SSE
- pytest + httpx, ruff

## Функции

| Компонент | Ответственность | Требования |
|-----------|-----------------|------------|
| `ingest` | приём батча показаний, валидация, пометка аномалий, запись в БД | FR-01, FR-03 |
| `rules` | машина состояний: 5 мин вне диапазона → предупреждение, 60 мин → критическое, 5 мин без данных → «нет данных» | FR-02, FR-07, FR-08 |
| `control` | команды оборудованию и их снятие, журнал | FR-09 |
| `domain` | партии, возраст и период, задачи ухода, контрольная масса, потери | FR-05, FR-06, FR-14, FR-15 |
| `reporting` | время в режиме, сводка за период, агрегаты | FR-18, KPI 1–3 |
| `stream` | SSE: `reading`, `camera_status`, `alert` | FR-11, NFR-01 |
| `scheduler` | тик правил, суточные агрегаты, вызов ML, генерация задач | FR-14, FR-16 |

## Взаимодействие

- **Эмулятор → Backend:** `POST /api/v1/ingest` — батч `{model_now, readings[]}`.
- **Backend → Эмулятор:** `POST /emu/{camera_id}/command` — команда оборудованию.
- **Backend → ML:** `POST /predict` — список активных партий.
- **Backend → Frontend:** REST + SSE (`/api/v1/stream`).
- **Backend → PostgreSQL:** единственный источник записи.

Контракты: `docs/api/ingest.md`, `docs/api/openapi.yaml`.

## Структура

```
backend/app/
├─ api/           # роутеры FastAPI
├─ services/      # domain (партии, возраст, задачи) и reporting (время в режиме, сводка)
├─ rules/         # валидация, машина состояний оповещений, control
├─ repositories/  # SQLAlchemy — единственное место записи в БД
├─ models/        # ORM-модели таблиц (docs/Arch.md §4)
├─ schemas/       # Pydantic-схемы, держать в согласии с docs/api/openapi.yaml
└─ jobs/          # APScheduler: тик правил, агрегаты, вызов ML, задачи ухода
```
