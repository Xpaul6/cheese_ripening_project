COMPOSE = docker compose --env-file .env -f infra/docker-compose.yml
PYTHON ?= python3
ML_REFERENCE_INFO ?= ml/artifacts/local/model_info.json

.DEFAULT_GOAL := help
.PHONY: help up down logs psql reset-db seed demo-seed demo-ml-seed test test-backend test-emulator test-ml smoke-ml train-ml train-ml-advanced tune-ml serve-ml lint lint-ml fmt api-docs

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

seed: ## Сгенерировать 200 партий и текущий CSV-снимок для ML
	$(PYTHON) -m emulator.generator

demo-seed: ## Зарегистрировать демонстрационную партию через backend
	$(PYTHON) -m backend.app.jobs.demo_seed

demo-ml-seed: ## Создать партию с полной синтетической телеметрией для ML-интеграции
	$(PYTHON) -m backend.app.jobs.ml_demo_seed

test: ## Тесты backend, эмулятора, frontend и ML (backend требует PostgreSQL)
	$(PYTHON) -m pytest backend/tests emulator/tests ml/tests frontend/tests

test-backend: ## Интеграционные тесты backend
	$(PYTHON) -m pytest backend/tests

test-emulator: ## Тесты эмулятора без PostgreSQL
	$(PYTHON) -m pytest emulator/tests

test-ml: ## Тесты ML без PostgreSQL
	$(PYTHON) -m pytest ml/tests

smoke-ml: ## Малое обучение и запуск HTTP ML-сервиса без PostgreSQL
	$(PYTHON) -m ml.smoke

train-ml: ## Обучить новую версию на data/batches.csv
	$(PYTHON) -m ml.train

train-ml-advanced: ## Ансамбль, динамические признаки и независимая калибровка
	$(PYTHON) -m ml.advanced --tune

tune-ml: ## Подобрать параметры по CV и переобучить на прежнем split
	$(PYTHON) -m ml.train --tune --reference-info $(ML_REFERENCE_INFO)

serve-ml: ## Запустить ML (задайте ML_MODEL_DIR и источник признаков)
	$(PYTHON) -m uvicorn ml.serve.app:app --port 8001

lint-ml: ## Линт ML и офлайн-генератора
	$(PYTHON) -m ruff check ml emulator/generator.py

lint: ## Проверить код backend, эмулятора, frontend и ML
	$(PYTHON) -m ruff check backend emulator ml frontend

fmt: ## Отформатировать код backend, эмулятора, frontend и ML
	$(PYTHON) -m ruff format backend emulator ml frontend

api-docs: ## Проверить, что openapi.yaml — валидный YAML
	@if $(PYTHON) -c "import yaml" 2>/dev/null; then \
		$(PYTHON) -c "import yaml; yaml.safe_load(open('docs/api/openapi.yaml')); print('openapi.yaml: OK')"; \
	elif command -v ruby >/dev/null 2>&1; then \
		ruby -ryaml -e 'YAML.load(File.read("docs/api/openapi.yaml")); puts "openapi.yaml: OK"'; \
	else \
		echo "Нужен pyyaml (pip install pyyaml) или ruby"; exit 1; \
	fi

.PHONY: serve-frontend test-frontend check-frontend
serve-frontend: ## Запустить дашборд на порту 8003
	$(PYTHON) -m uvicorn frontend.app:app --port 8003

test-frontend: ## Проверить шлюз frontend без БД
	$(PYTHON) -m pytest frontend/tests

check-frontend: ## Проверить статические модули frontend и Python
	node --check frontend/public/app.js
	node --check frontend/public/chart.js
	$(PYTHON) -m ruff check frontend
