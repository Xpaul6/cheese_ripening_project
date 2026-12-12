from datetime import UTC, datetime

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from emulator.generator import generate_batches
from ml.serve.app import create_app
from ml.serve.repository import CsvRepository
from ml.train import train


@pytest.fixture(autouse=True)
def isolate_artifact_mode(monkeypatch):
    monkeypatch.setenv("ML_ARTIFACT_MODE", "demo")


@pytest.fixture(scope="session")
def training_data():
    return generate_batches(30, seed=17)


@pytest.fixture(scope="session")
def model_dir(tmp_path_factory, training_data):
    directory = tmp_path_factory.mktemp("ml")
    source = directory / "batches.csv"
    training_data.to_csv(source, index=False)
    return train(source, directory / "model", seed=17, n_estimators=40)


@pytest.fixture
def snapshot(training_data):
    return (
        training_data[pd.to_datetime(training_data.date) <= "2025-02-14"]
        .drop(columns=["ready_age_days", "risk_level"])
        .copy()
    )


@pytest.fixture
def model_now():
    return datetime(2025, 2, 14, tzinfo=UTC)


@pytest.fixture
def client(tmp_path, model_dir, snapshot):
    source = tmp_path / "snapshot.csv"
    snapshot.to_csv(source, index=False)
    with TestClient(create_app(model_dir, CsvRepository(source))) as client:
        yield client
