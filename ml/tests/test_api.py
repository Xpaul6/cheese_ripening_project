import math
from datetime import date, timedelta

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ml.serve.app import create_app
from ml.serve.model import PredictionModel
from ml.serve.repository import CsvRepository


def test_api_predicts_using_model_clock(client):
    assert client.get("/health").status_code == 200
    assert client.get("/model/info").json()["feature_schema_version"] == 1
    response = client.post("/predict", json={"batch_ids": [3, 1, 2]})
    assert response.status_code == 200, response.text
    predictions = response.json()["predictions"]
    assert [p["batch_id"] for p in predictions] == [3, 1, 2]
    for prediction in predictions:
        assert prediction["computed_at"].startswith("2025-02-14T00:00:00")
        assert (
            date.fromisoformat(prediction["ready_date"]) - date(2025, 2, 14)
        ).days == prediction["days_left"]
        assert set(prediction["probabilities"]) == {"low", "medium", "high"}
        assert sum(prediction["probabilities"].values()) == pytest.approx(1)
        assert all(0 <= p <= 1 for p in prediction["probabilities"].values())
        assert prediction["risk_level"] == max(
            prediction["probabilities"], key=prediction["probabilities"].get
        )
        assert len(prediction["top_factors"]) == 3
        for factor in prediction["top_factors"]:
            assert isinstance(factor["value"], (int, float))
            assert isinstance(factor["unit"], str)
            if factor["impact"] > 0:
                assert factor["direction"] == "increases_risk"
            elif factor["impact"] < 0:
                assert factor["direction"] == "decreases_risk"


@pytest.mark.parametrize(
    "payload",
    [
        {"batch_ids": []},
        {"batch_ids": [0]},
        {"batch_ids": [True]},
        {"batch_ids": ["1"]},
        {"batch_ids": [1, 1]},
        {"batch_ids": [1], "extra": 1},
    ],
)
def test_reject_invalid_requests(client, payload):
    assert client.post("/predict", json=payload).status_code == 422


def test_unknown_batch_is_atomic_error(client):
    response = client.post("/predict", json={"batch_ids": [1, 99999]})
    assert response.status_code == 404
    assert response.json()["detail"]["missing_batch_ids"] == [99999]


def test_missing_model_is_not_healthy(tmp_path):
    with TestClient(
        create_app(tmp_path / "missing", CsvRepository(tmp_path / "missing.csv"))
    ) as client:
        assert client.get("/health").status_code == 503
        assert client.get("/model/info").status_code == 503
        assert client.post("/predict", json={"batch_ids": [1]}).status_code == 503


def test_missing_feature_source(model_dir, tmp_path):
    with TestClient(create_app(model_dir, CsvRepository(tmp_path / "missing.csv"))) as client:
        assert client.get("/health").status_code == 503
        assert client.post("/predict", json={"batch_ids": [1]}).status_code == 503


def test_stale_features_are_explicit_error(model_dir, snapshot, tmp_path):
    source = tmp_path / "stale.csv"
    snapshot.to_csv(source, index=False)
    repository = CsvRepository(source, "2025-02-15T00:00:00Z")
    with TestClient(create_app(model_dir, repository)) as client:
        assert client.post("/predict", json={"batch_ids": [1]}).status_code == 409


def test_future_rows_do_not_change_inference(model_dir, training_data, snapshot, model_now):
    model = PredictionModel(model_dir)
    assert model.predict(training_data, model_now, [1]) == model.predict(snapshot, model_now, [1])


def test_api_marks_extrapolation_without_calibrated_interval(model_dir, training_data, tmp_path):
    rows = training_data[training_data.batch_id == 1]
    source = tmp_path / "completed.csv"
    rows.to_csv(source, index=False)
    with TestClient(create_app(model_dir, CsvRepository(source))) as api:
        response = api.post("/predict", json={"batch_ids": [1]})
        assert response.status_code == 200, response.text
        result = response.json()["predictions"][0]
        assert result["validity"] == "out_of_domain"
        assert result["validity_reasons"] == ["age_outside_training_range"]
        assert result.get("ready_date_interval") is None


def test_negative_days_left_clamped(model_dir, snapshot, model_now, monkeypatch):
    model = PredictionModel(model_dir)
    monkeypatch.setattr(model.regressor, "predict", lambda x: np.zeros(len(x)))
    result = model.predict(snapshot, model_now, [1])[0]
    assert result["days_left"] == 0
    assert result["ready_date"] == "2025-02-14"


def test_demo_lists_latest_observed_batches_without_targets(client, snapshot):
    response = client.get("/demo/batches")
    assert response.status_code == 200
    body = response.json()
    assert body["model_now"].startswith("2025-02-14T00:00:00")
    assert len(body["batches"]) == snapshot.batch_id.nunique()
    assert [row["batch_id"] for row in body["batches"]] == sorted(snapshot.batch_id.unique())
    for batch in body["batches"]:
        latest = snapshot[snapshot.batch_id == batch["batch_id"]].iloc[-1]
        assert batch["age_days"] == latest.age_days
        assert batch["features_date"] == "2025-02-14"
        assert "ready_age_days" not in batch
        assert "risk_level" not in batch


def test_demo_batch_list_respects_explicit_model_time(tmp_path, model_dir, training_data):
    source = tmp_path / "history.csv"
    training_data.to_csv(source, index=False)
    with TestClient(create_app(model_dir, CsvRepository(source, "2025-02-01T00:00:00Z"))) as client:
        response = client.get("/demo/batches")
        assert response.status_code == 200
        assert all(batch["features_date"] == "2025-02-01" for batch in response.json()["batches"])


def test_demo_empty_snapshot(tmp_path, model_dir, snapshot):
    source = tmp_path / "history.csv"
    snapshot.to_csv(source, index=False)
    with TestClient(create_app(model_dir, CsvRepository(source, "2020-01-01T00:00:00Z"))) as client:
        assert client.get("/demo/batches").json()["batches"] == []


def test_demo_unavailable_source(model_dir, tmp_path):
    with TestClient(create_app(model_dir, CsvRepository(tmp_path / "absent.csv"))) as client:
        assert client.get("/demo/batches").status_code == 503
        # The page still opens so it can present the source error.
        assert client.get("/").status_code == 200


def test_demo_static_assets(client):
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-cache"
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/app.css").status_code == 200


@pytest.mark.parametrize("error_days", [-2, 0, 3])
def test_demo_compares_rounded_dates(
    tmp_path, model_dir, snapshot, training_data, monkeypatch, error_days
):
    source, outcomes = tmp_path / "current.csv", tmp_path / "outcomes.csv"
    snapshot.to_csv(source, index=False)
    training_data.to_csv(outcomes, index=False)
    batch = training_data[training_data.batch_id == 1].iloc[0]
    duration = math.ceil(batch.ready_age_days)
    actual = date.fromisoformat(batch.started_at) + timedelta(days=duration)
    with TestClient(create_app(model_dir, CsvRepository(source), outcomes)) as client:
        monkeypatch.setattr(
            client.app.state.model.regressor,
            "predict",
            lambda features: np.full(len(features), duration + error_days),
        )
        response = client.post("/demo/predict", json={"batch_ids": [1]})
        assert response.status_code == 200, response.text
        prediction = response.json()["predictions"][0]
        assert prediction["comparison_status"] == "available"
        assert prediction["actual_ready_date"] == actual.isoformat()
        assert prediction["error_days"] == error_days
        assert prediction["absolute_error_days"] == abs(error_days)


def test_comparison_does_not_feed_outcomes_to_prediction(
    tmp_path, model_dir, snapshot, training_data
):
    source, outcomes = tmp_path / "current.csv", tmp_path / "outcomes.csv"
    snapshot.to_csv(source, index=False)
    training_data.to_csv(outcomes, index=False)
    with TestClient(create_app(model_dir, CsvRepository(source), outcomes)) as client:
        body = {"batch_ids": [1]}
        original = client.post("/predict", json=body).json()
        comparison = client.post("/demo/predict", json=body).json()["predictions"][0]
        training_data.loc[training_data.batch_id == 1, "ready_age_days"] -= 1
        training_data.to_csv(outcomes, index=False)
        changed = client.post("/demo/predict", json=body).json()["predictions"][0]
        assert client.post("/predict", json=body).json() == original
        assert "actual_ready_date" not in original["predictions"][0]
        assert changed["ready_date"] == comparison["ready_date"]
        assert changed["error_days"] == comparison["error_days"] + 1


def test_comparison_without_configured_outcomes(client):
    client.app.state.outcomes = None
    result = client.post("/demo/predict", json={"batch_ids": [1]}).json()["predictions"][0]
    assert result["comparison_status"] == "not_configured"
    assert result["actual_ready_date"] is None
    assert result["absolute_error_days"] is None


def test_demo_zero_impact_omits_optional_direction(client, monkeypatch):
    monkeypatch.setattr(
        client.app.state.model,
        "risk_impacts",
        lambda features: np.zeros((len(features), len(features.columns))),
    )
    result = client.post("/demo/predict", json={"batch_ids": [1]}).json()["predictions"][0]
    assert all("direction" not in factor for factor in result["top_factors"])
    assert result["actual_ready_date"] is None


@pytest.mark.parametrize(
    "case, status",
    [
        ("missing_file", "unavailable"),
        ("missing_batch", "missing_outcome"),
        ("unfinished", "missing_outcome"),
        ("wrong_start", "unavailable"),
        ("invalid_duration", "unavailable"),
    ],
)
def test_comparison_unavailable_still_returns_prediction(
    tmp_path, model_dir, snapshot, training_data, case, status
):
    source, outcomes = tmp_path / "current.csv", tmp_path / "outcomes.csv"
    snapshot.to_csv(source, index=False)
    data = training_data.copy()
    if case == "missing_batch":
        data = data[data.batch_id != 1]
    elif case == "unfinished":
        data = data[data.age_days <= 30]
    elif case == "wrong_start":
        data.loc[data.batch_id == 1, "started_at"] = "2000-01-01"
    elif case == "invalid_duration":
        data.loc[data.batch_id == 1, "ready_age_days"] = np.nan
    if case != "missing_file":
        data.to_csv(outcomes, index=False)
    with TestClient(create_app(model_dir, CsvRepository(source), outcomes)) as client:
        response = client.post("/demo/predict", json={"batch_ids": [1]})
        assert response.status_code == 200
        prediction = response.json()["predictions"][0]
        assert prediction["comparison_status"] == status
        assert prediction["ready_date"]
        assert prediction["actual_ready_date"] is None
        assert prediction["error_days"] is None
