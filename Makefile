COMPOSE = docker compose --env-file .env -f infra/docker-compose.yml
PYTHON ?= python3

.DEFAULT_GOAL := help
.PHONY: help up down logs psql reset-db seed demo-seed test test-backend test-emulator lint fmt api-docs

help: ## Показать список целей
	@grep -E '^[a-z-]+:.*?## ' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

.env:
	@test -f .env || { cp .env.example .env && echo "Создан .env из .env.example"; }

up: .env ## Поднять PostgreSQL
	$(COMPOSE) up -d --wait db
	@echo "PostgreSQL: localhost:$$(grep -E '^POSTGRES_PORT=' .env | cut -d= -f2 || echo 5432)"

down: .env ## Остановить контейнеры (данные сохраняются)
	$(COMPOSE) down

logs: .env ## Логи БД
	$(COMPOSE) logs -f db

psql: .env ## Открыть psql внутри контейнера
	$(COMPOSE) exec db sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'

reset-db: .env ## Удалить volume с данными и поднять БД заново
	$(COMPOSE) down -v
	$(COMPOSE) up -d --wait db

seed: ## TODO: сгенерировать синтетику (эмулятор + ~200 партий для ML)
	@echo "seed: цель ещё не реализована — ждёт эмулятор/генератор"

demo-seed: ## Зарегистрировать демонстрационную партию через backend
	$(PYTHON) -m backend.app.jobs.demo_seed

test: ## Тесты backend и эмулятора (нужен PostgreSQL)
	$(PYTHON) -m pytest backend/tests emulator/tests

test-backend: ## Интеграционные тесты backend
	$(PYTHON) -m pytest backend/tests

test-emulator: ## Тесты эмулятора без PostgreSQL
	$(PYTHON) -m pytest emulator/tests

lint: ## Проверить код backend и эмулятора
	$(PYTHON) -m ruff check backend emulator

fmt: ## Отформатировать код backend и эмулятора
	$(PYTHON) -m ruff format backend emulator

api-docs: ## Проверить, что openapi.yaml — валидный YAML
	@if $(PYTHON) -c "import yaml" 2>/dev/null; then \
		$(PYTHON) -c "import yaml; yaml.safe_load(open('docs/api/openapi.yaml')); print('openapi.yaml: OK')"; \
	elif command -v ruby >/dev/null 2>&1; then \
		ruby -ryaml -e 'YAML.load(File.read("docs/api/openapi.yaml")); puts "openapi.yaml: OK"'; \
	else \
		echo "Нужен pyyaml (pip install pyyaml) или ruby"; exit 1; \
	fi
