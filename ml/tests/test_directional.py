import json
from datetime import UTC, datetime

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from emulator.directional import SCENARIOS
from emulator.generator import generate_batches
from ml.advanced import train_advanced
from ml.advanced_features import build_advanced_features
from ml.directional_features import (
    DAILY_DIRECTIONAL,
    DIRECTIONAL_FEATURES,
    DIRECTIONAL_LABELS,
    DIRECTIONAL_UNITS,
    build_directional_features,
)
from ml.serve.app import create_app
from ml.serve.model import PredictionModel
from ml.serve.repository import CsvRepository


@pytest.fixture(scope="module")
def directional_data():
    return generate_batches(120, 17, profile="directional")


def test_directional_history_is_causal_sorted_and_batch_isolated(directional_data):
    full = build_directional_features(directional_data.sample(frac=1, random_state=1))
    prefix = build_directional_features(directional_data[directional_data.age_days <= 12])
    pd.testing.assert_frame_equal(full[full.age_days <= 12].reset_index(drop=True), prefix)
    one = prefix[prefix.batch_id == 2]
    source = directional_data[directional_data.batch_id == 2].head(12)
    assert one.iloc[-1].degree_hours_hot_total == pytest.approx(source.degree_hours_hot.sum())
    assert one.iloc[-1].hours_cold_7d == pytest.approx(source.hours_cold.tail(7).sum())
    assert len(DIRECTIONAL_FEATURES) == len(set(DIRECTIONAL_FEATURES)) == 55
    assert set(DIRECTIONAL_LABELS) == set(DIRECTIONAL_UNITS) == set(DIRECTIONAL_FEATURES)
    assert np.isfinite(prefix[DIRECTIONAL_FEATURES]).all().all()


@pytest.mark.parametrize("invalid", ["absent", "null", "negative", "infinite", "hours"])
def test_v3_refuses_unknown_or_invalid_directions(directional_data, invalid):
    data = directional_data.copy()
    if invalid == "absent":
        data = data.drop(columns=["hours_hot"])
    else:
        data.loc[0, "hours_hot"] = {
            "null": np.nan,
            "negative": -1,
            "infinite": np.inf,
            "hours": 25,
        }[invalid]
    with pytest.raises(ValueError):
        build_directional_features(data)
    # Existing v2 artifacts deliberately ignore newly added nullable columns.
    assert not build_advanced_features(data).empty


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_synthetic_scenarios_are_complete_reproducible_and_bounded(scenario):
    data = generate_batches(3, 19, profile="directional", scenario=scenario)
    pd.testing.assert_frame_equal(
        data, generate_batches(3, 19, profile="directional", scenario=scenario)
    )
    assert (data.hours_hot + data.hours_cold <= 24 + 1e-10).all()
    assert (data.hours_dry + data.hours_wet <= 24 + 1e-10).all()
    assert (
        data.groupby("batch_id").age_days.max()
        >= np.ceil(data.groupby("batch_id").ready_age_days.first())
    ).all()
    assert np.allclose(data.hours_out_temp, data.hours_hot + data.hours_cold)
    assert np.allclose(data.hours_out_rh, data.hours_dry + data.hours_wet)
    assert data[DAILY_DIRECTIONAL].notna().all().all()
    build_directional_features(data, training=True)
    assert not set(DAILY_DIRECTIONAL) & set(generate_batches(3).columns)


def test_v3_training_and_http_prediction(tmp_path, directional_data):
    source = tmp_path / "data.csv"
    directional_data.to_csv(source, index=False)
    baseline = train_advanced(source, tmp_path / "baseline", seed=17, members=2, n_estimators=5)
    output = train_advanced(
        source,
        tmp_path / "model",
        seed=17,
        members=2,
        n_estimators=12,
        feature_schema=3,
        reference_info=baseline / "model_info.json",
    )
    model = PredictionModel(output)
    reference = json.loads((baseline / "model_info.json").read_text(encoding="utf-8"))
    assert model.info["split"] == reference["split"]
    features = model.build_features(directional_data[directional_data.age_days <= 30])
    features = features.groupby("batch_id").tail(1)[model.features].iloc[:4]
    high, low = model.classes.index("high"), model.classes.index("low")
    baseline = (
        np.mean([e.expected_value[high] - e.expected_value[low] for e in model.explainers])
        / model.classifier.temperature
    )
    probabilities = model.classifier.predict_proba(features)
    np.testing.assert_allclose(
        model.risk_impacts(features).sum(axis=1) + baseline,
        np.log(probabilities[:, high] / probabilities[:, low]),
        atol=1e-10,
    )
    snapshot = directional_data[pd.to_datetime(directional_data.date) <= "2025-02-14"]
    snapshot = snapshot.drop(columns=["ready_age_days", "risk_level"])
    snapshot.to_csv(tmp_path / "snapshot.csv", index=False)
    repository = CsvRepository(tmp_path / "snapshot.csv", datetime(2025, 2, 14, tzinfo=UTC))
    with TestClient(create_app(model_dir=output, repository=repository)) as client:
        response = client.post("/predict", json={"batch_ids": [1, 2]})
        assert response.status_code == 200, response.text
        for row in response.json()["predictions"]:
            assert sum(row["probabilities"].values()) == pytest.approx(1)
            assert all(
                factor["label"] and factor["unit"] is not None for factor in row["top_factors"]
            )
    with pytest.raises(ValueError, match="направленная история"):
        model.predict(snapshot.drop(columns=["hours_hot"]), datetime(2025, 2, 14, tzinfo=UTC), [1])
