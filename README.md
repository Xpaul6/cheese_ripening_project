# Система управления созреванием сыра

Прототип системы контроля и управления микроклиматом камер созревания сыра.
Учебный проект: 3 камеры, один вид сыра, синтетические данные, локальный запуск.

Система связывает показания камеры с конкретной партией и её возрастом: следит
за режимом, поднимает оповещения, выдаёт команды оборудованию, ведёт историю
условий партии, прогнозирует дату готовности и риск брака.

## Документация

| Документ | Что внутри |
|----------|------------|
| [`docs/Arch.md`](docs/Arch.md) | архитектура: модули, потоки данных, модель данных, ML-контур — источник истины |
| [`docs/api/openapi.yaml`](docs/api/openapi.yaml) | контракт backend API |
| [`docs/api/ingest.md`](docs/api/ingest.md) | детальный контракт приёма показаний и правила валидации |
| [`docs/ТЗ_Управление_созреванием_сыра.docx`](docs/ТЗ_Управление_созреванием_сыра.docx) | техническое задание |
| [`AGENTS.md`](AGENTS.md) | правила репозитория: запуск, тесты, ветки, что нельзя коммитить |

## Состав

| Модуль | Стек | Документация |
|--------|------|--------------|
| Эмулятор датчиков | Python, FastAPI, httpx | [`emulator/README.md`](emulator/README.md) |
| Backend API | Python, FastAPI, SQLAlchemy, PostgreSQL | [`backend/README.md`](backend/README.md) |
| ML-сервис | Python, FastAPI, LightGBM, SHAP | [`ml/README.md`](ml/README.md) |
| Frontend | HTML, CSS, ES modules, FastAPI gateway | [`frontend/README.md`](frontend/README.md) |
| Инфраструктура | Docker Compose, PostgreSQL 16 | [`infra/README.md`](infra/README.md) |

## Быстрый старт

Нужен только Docker Compose: весь стек собирается и запускается одной командой.

```bash
cp .env.example .env      # один раз
make up                   # или: docker compose -f infra/docker-compose.yml up --build
```

`make up` собирает образы, применяет миграции и ждёт готовности сервисов.
Первый запуск ML занимает 1–2 минуты: сервис генерирует синтетику и обучает
модель, дальше использует её из volume.

| Сервис | Адрес |
|--------|-------|
| Панель камер (эмулятор + UI) | `http://localhost:8002/` |
| Backend API / Swagger | `http://localhost:8000/docs` |
| ML-сервис (демо-страница) | `http://localhost:8001/` |
| PostgreSQL | `localhost:5432` |

Полезные команды: `make ps`, `make logs`, `make down`, `make reset-db`,
`make demo-seed-docker` (регистрирует демонстрационную партию).

### Запуск с хоста

Для отладки сервисы можно запускать вне Docker. Поднимите только БД
(`make up-db`), создайте окружение и запустите нужный сервис:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r backend/requirements-dev.txt -r emulator/requirements-dev.txt
alembic -c backend/alembic.ini upgrade head
uvicorn backend.app.main:app --port 8000
```

Во втором терминале запустите эмулятор:

```bash
source .venv/bin/activate
uvicorn emulator.emulator:app --port 8002
```

В третьем терминале зарегистрируйте демонстрационную партию:

```bash
source .venv/bin/activate
make demo-seed
```

В отдельном терминале установите `python -m pip install -r frontend/requirements-dev.txt`
и запустите `make serve-frontend`. Откройте **http://localhost:8003/**.
Интерфейс и порядок проверки описаны в [frontend/README.md](frontend/README.md).
Эмулятор начнёт отправлять показания
автоматически. При нестандартных портах укажите соответствующие
`POSTGRES_PORT`, `DATABASE_URL`, `BACKEND_URL`, `EMULATOR_URL` в `.env`
и подставьте порты сервисов в команды Uvicorn.

## Демонстрация ML

ML можно запустить без PostgreSQL: генерация 200 партий → обучение → HTTP-прогноз
с SHAP-объяснениями и страницей сравнения с итогом синтетики. Команды для
PowerShell и Linux — в [ml/README.md](ml/README.md).
`make seed` создаёт CSV после установки ML-зависимостей, `make train-ml`
обучает модель, `make tune-ml` подбирает параметры с разделением по партиям.
`make test-ml` и `make smoke-ml` проверяют модуль без БД. Цели `test`, `lint`
и `fmt` включают ML; для полного `make test` установите также
`python -m pip install -r ml/requirements-dev.txt`.
Для полного цикла с основной панелью используйте SQL-режим:
миграция создаёт суточную витрину, backend автоматически пересчитывает прогнозы
по модельным суткам и сохраняет их. Запуск и демонстрационная партия с полной
историей описаны в [backend/README.md](backend/README.md#интеграция-с-ml).

## Демонстрация телеметрии

[Последовательность показа](emulator/README.md) описывает все обязательные
сценарии и дополнительную проверку полного обрыва.
[Отчёт прогона 1–7](docs/demo-acceptance.md) содержит результаты и условия проверки.

```bash
make test lint api-docs
```

## Требования к приёмке

MVP принимается, если сценарии 1–7 из раздела 7.1 ТЗ проходят подряд на одной
демонстрации без перезапуска. Сценарии 8–10 относятся к полной защите.
