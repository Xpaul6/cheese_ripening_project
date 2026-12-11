import json

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from emulator.generator import generate_batches
from ml.advanced import train_advanced
from ml.advanced_features import ADVANCED_FEATURES, build_advanced_features
from ml.benchmark import benchmark
from ml.ensemble import conformal_radius
from ml.serve.app import create_app
from ml.serve.model import PredictionModel
from ml.serve.repository import CsvRepository


@pytest.fixture(scope="module")
def advanced_artifact(tmp_path_factory):
    root = tmp_path_factory.mktemp("advanced")
    data = generate_batches(120, seed=82, profile="varied")
    data.to_csv(root / "batches.csv", index=False)
    output = train_advanced(
        root / "batches.csv", root / "model", seed=82, members=2, n_estimators=12
    )
    return output, data


def test_varied_synthetic_is_reproducible_and_has_all_risks():
    data = generate_batches(90, 71, profile="varied")
    pd.testing.assert_frame_equal(data, generate_batches(90, 71, profile="varied"))
    assert set(data.risk_level) == {"low", "medium", "high"}
    assert (
        data.groupby("batch_id").age_days.max()
        >= np.ceil(data.groupby("batch_id").ready_age_days.first())
    ).all()


def test_extended_features_are_causal(advanced_artifact):
    _, data = advanced_artifact
    all_features = build_advanced_features(data)
    prefix = build_advanced_features(data[data.age_days <= 12])
    pd.testing.assert_frame_equal(
        all_features[all_features.age_days <= 12].reset_index(drop=True), prefix
    )
    assert np.isfinite(prefix[ADVANCED_FEATURES]).all().all()
    assert len(ADVANCED_FEATURES) == len(set(ADVANCED_FEATURES))
    assert not {"batch_id", "ready_age_days", "risk_level"}.intersection(ADVANCED_FEATURES)


def test_all_four_partitions_are_disjoint(advanced_artifact):
    output, data = advanced_artifact
    info = json.loads((output / "model_info.json").read_text(encoding="utf-8"))
    parts = [
        set(info["split"][key + "_batch_ids"]) for key in ["fit", "probability", "interval", "test"]
    ]
    for i, part in enumerate(parts):
        assert all(not part & other for other in parts[i + 1 :])
    assert set.union(*parts) == set(data.batch_id.unique())
    assert (
        info["calibration"]["calibrated_log_loss"] <= info["calibration"]["uncalibrated_log_loss"]
    )
    assert info["uncertainty"]["radius_days"] >= 0
    assert 0 <= info["evaluation"]["simultaneous_batch_coverage_ages_7_42"] <= 1
    assert set(info["evaluation"]["by_age"]) == {"7", "14", "21", "30", "42"}


def test_calibrated_ensemble_shap_exactly_explains_deployed_log_odds(advanced_artifact):
    output, data = advanced_artifact
    model = PredictionModel(output)
    features = build_advanced_features(data[data.age_days <= 30]).groupby("batch_id").tail(1)
    features = features[ADVANCED_FEATURES].iloc[:4]
    impact = model.risk_impacts(features)
    high, low = model.classes.index("high"), model.classes.index("low")
    baseline = (
        np.mean([e.expected_value[high] - e.expected_value[low] for e in model.explainers])
        / model.classifier.temperature
    )
    probabilities = model.classifier.predict_proba(features)
    np.testing.assert_allclose(
        impact.sum(axis=1) + baseline,
        np.log(probabilities[:, high] / probabilities[:, low]),
        atol=1e-10,
    )


def test_advanced_artifact_serves_existing_contract(advanced_artifact, tmp_path):
    output, data = advanced_artifact
    snapshot = data[data.date <= "2025-02-14"].drop(columns=["risk_level", "ready_age_days"])
    source = tmp_path / "snapshot.csv"
    snapshot.to_csv(source, index=False)
    with TestClient(create_app(output, CsvRepository(source))) as client:
        assert client.get("/health").status_code == 200
        response = client.post("/predict", json={"batch_ids": [1, 2, 3]})
        assert response.status_code == 200, response.text
        for prediction in response.json()["predictions"]:
            assert len(prediction["top_factors"]) == 3
            assert sum(prediction["probabilities"].values()) == pytest.approx(1)


def test_conformal_rank_and_insufficient_sample():
    # ceil((9+1)*0.9)=9: finite-sample corrected maximum, not ordinary 90th percentile.
    assert conformal_radius(np.arange(9), 0.9) == 8
    with pytest.raises(ValueError, match="Too few"):
        conformal_radius([1, 2], 0.9)


def test_benchmark_excludes_training_batches(advanced_artifact, tmp_path):
    output, data = advanced_artifact
    result = benchmark(output, output.parent / "batches.csv")
    assert result["batches"] == 24
    with pytest.raises(ValueError, match="independent"):
        benchmark(output, output.parent / "batches.csv", independent=True)
    independent = tmp_path / "independent.csv"
    generate_batches(30, 583, profile="varied").to_csv(independent, index=False)
    result = benchmark(output, independent, independent=True)
    assert result["batches"] == 30


def test_advanced_refuses_tiny_data(tmp_path):
    source = tmp_path / "tiny.csv"
    generate_batches(30).to_csv(source, index=False)
    with pytest.raises(ValueError, match="90"):
        train_advanced(source, tmp_path / "model")


def test_metadata_detects_incompatible_feature_order(advanced_artifact, tmp_path):
    import shutil

    source, _ = advanced_artifact
    target = tmp_path / "model"
    shutil.copytree(source, target)
    path = target / "model_info.json"
    info = json.loads(path.read_text(encoding="utf-8"))
    info["features"] = list(reversed(info["features"]))
    path.write_text(json.dumps(info), encoding="utf-8")
    with pytest.raises(ValueError, match="Несовместимая"):
        PredictionModel(target)


def test_refine_risk_preserves_readiness_and_blocks_training_benchmark(advanced_artifact, tmp_path):
    from ml.risk_training import refine_risk

    output, data = advanced_artifact
    source = tmp_path / "risk.csv"
    generate_batches(90, 529).to_csv(source, index=False)
    refined = refine_risk(
        output, source, tmp_path / "refined", members=2, tune=False, n_estimators=8
    )
    old, new = PredictionModel(output), PredictionModel(refined)
    features = build_advanced_features(data).iloc[:10][ADVANCED_FEATURES]
    np.testing.assert_array_equal(old.regressor.predict(features), new.regressor.predict(features))
    assert np.isfinite(new.classifier.predict_proba(features)).all()
    with pytest.raises(ValueError, match="обучающие партии риска"):
        benchmark(refined, source, independent=True)
