import os
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.command import downgrade, upgrade
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend.app import database, main
from backend.app.api import alerts, camera_history, telemetry
from backend.app.models.telemetry import CameraRuleState
from backend.app.services import command_delivery


@pytest.fixture(scope="session")
def db_sessions():
    url = os.getenv("TEST_DATABASE_URL", database.DATABASE_URL)
    schema = f"test_telemetry_{uuid4().hex}"
    engine = create_engine(url)
    test_engine = create_engine(
        url, connect_args={"options": f"-c search_path={schema} -c timezone=Europe/Moscow"}
    )
    with engine.begin() as connection:
        connection.execute(text(f"CREATE SCHEMA {schema}"))
    try:
        config = Config(Path(__file__).resolve().parents[1] / "alembic.ini")
        with test_engine.connect() as connection:
            config.attributes["connection"] = connection
            upgrade(config, "head")
        yield sessionmaker(bind=test_engine)
        with test_engine.connect() as connection:
            config.attributes["connection"] = connection
            downgrade(config, "base")
    finally:
        test_engine.dispose()
        with engine.begin() as connection:
            connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        engine.dispose()


@pytest.fixture
def client(db_sessions, monkeypatch):
    with db_sessions.begin() as session:
        session.execute(
            text(
                "TRUNCATE alert_comments, commands, alerts, readings, camera_rule_state RESTART IDENTITY"
            )
        )
        session.execute(text("UPDATE model_clock SET model_now = NULL, started_at = NULL"))
        session.add_all(CameraRuleState(camera_id=camera_id) for camera_id in (1, 2, 3))
    monkeypatch.setattr(alerts, "Session", db_sessions)
    monkeypatch.setattr(telemetry, "Session", db_sessions)
    monkeypatch.setattr(camera_history, "Session", db_sessions)
    monkeypatch.setattr(command_delivery, "send_command", lambda *args: None)
    monkeypatch.setattr(main, "Session", db_sessions)
    with TestClient(main.app) as client:
        yield client
