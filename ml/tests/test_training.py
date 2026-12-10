import json

import numpy as np
import pytest

from ml.features import FEATURES, build_features
from ml.serve.model import PredictionModel
from ml.train import train


def test_split_and_metrics(model_dir):
    info = json.loads((model_dir / "model_info.json").read_text(encoding="utf-8"))
    train_ids = set(info["split"]["train_batch_ids"])
    test_ids = set(info["split"]["test_batch_ids"])
    assert len(train_ids) == 24 and len(test_ids) == 6
    assert not train_ids.intersection(test_ids)
    assert len(train_ids | test_ids) == 30
    assert info["metrics"]["mae_days"] >= 0
    assert 0 <= info["metrics"]["macro_f1"] <= 1
    assert np.asarray(info["metrics"]["confusion_matrix"]).sum() == 6
    assert len(info["data_sha256"]) == 64
    assert (model_dir / "models.joblib").is_file()


def test_shap_explains_high_vs_low_log_odds(model_dir, snapshot):
    model = PredictionModel(model_dir)
    data = build_features(snapshot).groupby("batch_id").tail(1)[FEATURES].iloc[:3]
    impacts = model.risk_impacts(data)
    raw = model.classifier.predict(data, raw_score=True)
    high, low = model.classes.index("high"), model.classes.index("low")
    baseline = model.explainer.expected_value[high] - model.explainer.expected_value[low]
    np.testing.assert_allclose(
        impacts.sum(axis=1) + baseline, raw[:, high] - raw[:, low], atol=1e-10
    )


def test_refuse_tiny_dataset(tmp_path, training_data):
    source = tmp_path / "small.csv"
    training_data[training_data.batch_id <= 3].to_csv(source, index=False)
    with pytest.raises(ValueError, match="минимум 30"):
        train(source, tmp_path / "model")


def test_refuse_unfinished_batches(tmp_path, training_data):
    source = tmp_path / "unfinished.csv"
    training_data[training_data.age_days <= 30].to_csv(source, index=False)
    with pytest.raises(ValueError, match="завершённых партий"):
        train(source, tmp_path / "model")


def test_artifacts_are_not_overwritten(tmp_path, model_dir, training_data):
    source = tmp_path / "data.csv"
    training_data.to_csv(source, index=False)
    original = (model_dir / "models.joblib").read_bytes()
    with pytest.raises(FileExistsError):
        train(source, model_dir, n_estimators=2)
    assert (model_dir / "models.joblib").read_bytes() == original


def test_tuning_preserves_holdout_and_groups_batches(
    tmp_path, model_dir, monkeypatch, snapshot, model_now
):
    import ml.tuning as tuning

    monkeypatch.setattr(tuning, "REGRESSION_CANDIDATES", [{}, {"n_estimators": 8, "num_leaves": 3}])
    monkeypatch.setattr(tuning, "CLASSIFICATION_CANDIDATES", [{}])
    source = model_dir.parent / "batches.csv"
    reference = json.loads((model_dir / "model_info.json").read_text(encoding="utf-8"))
    output = train(
        source,
        tmp_path / "tuned",
        seed=999,
        n_estimators=5,
        tune=True,
        reference_info=model_dir / "model_info.json",
    )
    info = json.loads((output / "model_info.json").read_text(encoding="utf-8"))
    assert info["split"] == reference["split"]
    heldout = set(info["split"]["test_batch_ids"])
    train_ids = set(info["split"]["train_batch_ids"])
    validation_ids = []
    for fold in info["tuning"]["folds"]:
        training = set(fold["train_batch_ids"])
        validation = set(fold["validation_batch_ids"])
        assert not training & validation
        assert not (training | validation) & heldout
        assert training | validation == train_ids
        validation_ids.extend(validation)
    assert len(validation_ids) == len(set(validation_ids)) == len(train_ids)
    trials = info["tuning"]["regression_trials"]
    assert (
        info["model_params"]["regressor"] == min(trials, key=lambda x: x["mean_mae_days"])["params"]
    )
    assert len(PredictionModel(output).predict(snapshot, model_now, [1])) == 1


def test_reference_model_rejects_changed_dataset(tmp_path, model_dir, training_data):
    source = tmp_path / "changed.csv"
    data = training_data.copy()
    data.loc[data.batch_id == 1, "ready_age_days"] -= 0.1
    data.to_csv(source, index=False)
    with pytest.raises(ValueError, match="не совпадают"):
        train(source, tmp_path / "model", reference_info=model_dir / "model_info.json")


def test_reference_model_rejects_overlapping_split(tmp_path, model_dir):
    reference = json.loads((model_dir / "model_info.json").read_text(encoding="utf-8"))
    reference["split"]["train_batch_ids"][0] = reference["split"]["test_batch_ids"][0]
    metadata = tmp_path / "bad_reference.json"
    metadata.write_text(json.dumps(reference), encoding="utf-8")
    with pytest.raises(ValueError, match="Некорректный split"):
        train(model_dir.parent / "batches.csv", tmp_path / "model", reference_info=metadata)
