-- Выполняется один раз при первом создании volume cheese_pgdata
-- (образ postgres запускает файлы из /docker-entrypoint-initdb.d).
--
-- Создаёт роль только для чтения, от которой ML-сервис читает признаки.
-- Пароль зафиксирован здесь и должен совпадать с ML_DATABASE_URL в .env.
-- Если меняете пароль — меняйте в обоих местах; при уже созданном volume
-- скрипт повторно не выполнится (нужен make reset-db).

CREATE ROLE cheese_readonly WITH LOGIN PASSWORD 'cheese_readonly_dev';

GRANT CONNECT ON DATABASE cheese TO cheese_readonly;
GRANT USAGE ON SCHEMA public TO cheese_readonly;

-- Init-скрипты выполняются от имени POSTGRES_USER (роль cheese, суперпользователь),
-- поэтому FOR ROLE cheese покрывает таблицы, которые создаст backend через Alembic.
ALTER DEFAULT PRIVILEGES FOR ROLE cheese IN SCHEMA public
    GRANT SELECT ON TABLES TO cheese_readonly;

-- На случай, если таблицы уже существуют (повторный запуск на готовой БД).
GRANT SELECT ON ALL TABLES IN SCHEMA public TO cheese_readonly;
