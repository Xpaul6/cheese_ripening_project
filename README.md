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
| Эмулятор датчиков | Python, FastAPI, numpy | [`emulator/README.md`](emulator/README.md) |
| Backend API | Python, FastAPI, SQLAlchemy, PostgreSQL | [`backend/README.md`](backend/README.md) |
| ML-сервис | Python, FastAPI, LightGBM, SHAP | [`ml/README.md`](ml/README.md) |
| Frontend | не выбран | [`frontend/README.md`](frontend/README.md) |
| Инфраструктура | Docker Compose, PostgreSQL 16 | [`infra/README.md`](infra/README.md) |

## Быстрый старт

Нужны Docker и Python 3.12. Платные сервисы не используются.

```bash
cp .env.example .env      # один раз
make up                   # PostgreSQL в Docker
make api-docs             # проверить контракт API
make help                 # все команды
```

| Сервис | Адрес |
|--------|-------|
| PostgreSQL | `localhost:5432` |
| Backend API | `http://localhost:8000` |
| ML-сервис | `http://localhost:8001` |
| Эмулятор | `http://localhost:8002` |

Compose поднимает PostgreSQL. Первый рабочий срез backend запускается
отдельно по инструкции в [backend/README.md](backend/README.md).
Цели `test`, `lint` и `fmt` работают для backend. Цель `seed` резервируется
для будущего генератора синтетики.

## Требования к приёмке

MVP принят, если сценарии 1–7 из ТЗ проходят подряд на одной демонстрации без
перезапуска. Подробности — раздел 6.1 ТЗ.
