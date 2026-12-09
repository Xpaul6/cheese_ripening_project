# Инфраструктура и запуск

Всё, что нужно, чтобы поднять прототип локально. Платные облачные сервисы не используются (ограничение бюджета ТЗ).

## Состав

- `docker-compose.yml` — PostgreSQL 16. Остальные сервисы (backend, ML, эмулятор, frontend) добавляются по мере готовности.
- `../.env.example` — шаблон переменных окружения. Скопируйте в `../.env` и при необходимости поправьте.

## Порты

| Сервис | Порт |
|--------|------|
| PostgreSQL | 5432 |
| Backend | 8000 |
| ML | 8001 |
| Эмулятор (панель сценариев) | 8002 |
| Frontend | определится вместе со стеком |

## Запуск БД

```bash
cp .env.example .env
make up
```

Проверка: `docker compose -f infra/docker-compose.yml ps` — сервис `db` в состоянии `healthy`
(`pg_isready`). Данные лежат в volume `cheese_pgdata` и переживают перезапуск
(NFR-03).

## Остановка

```bash
docker compose -f infra/docker-compose.yml down          # остановить, данные сохранить
docker compose -f infra/docker-compose.yml down -v       # остановить и удалить данные
```
