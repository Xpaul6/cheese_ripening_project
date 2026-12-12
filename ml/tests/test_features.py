import numpy as np
import pandas as pd
import pytest

from emulator.generator import generate_batches
from ml.features import FEATURES, build_features


def test_generator_reproducibility_and_all_risks():
    data = generate_batches(30, 7)
    pd.testing.assert_frame_equal(data, generate_batches(30, 7))
    assert not data.equals(generate_batches(30, 8))
    assert set(data.risk_level) == {"low", "medium", "high"}


def test_generator_cli_preserves_separate_cohort_ids(tmp_path, monkeypatch):
    from emulator.generator import main

    training, snapshot = tmp_path / "training.csv", tmp_path / "snapshot.csv"
    monkeypatch.setattr(
        "sys.argv",
        [
            "generator",
            "--batches",
            "3",
            "--id-offset",
            "100",
            "--output",
            str(training),
            "--snapshot-output",
            str(snapshot),
        ],
    )
    main()
    assert set(pd.read_csv(training).batch_id) == {101, 102, 103}
    assert set(pd.read_csv(snapshot).batch_id) == {101, 102, 103}


def test_features_use_only_observed_prefix(training_data):
    full = build_features(training_data, training=True)
    prefix = build_features(training_data[training_data.age_days <= 15], training=True)
    pd.testing.assert_frame_equal(full[full.age_days <= 15].reset_index(drop=True), prefix)
    assert not {"batch_id", "ready_age_days", "risk_level", "date"}.intersection(FEATURES)


def test_cumulative_and_seven_day_features(training_data):
    data = training_data[(training_data.batch_id == 1) & (training_data.age_days <= 9)].copy()
    data["hours_out_temp"] = 1.0
    data["crit_alerts"] = 1
    data["max_deviation"] = np.arange(1, 10)
    features = build_features(data.sample(frac=1, random_state=4))
    last = features.iloc[-1]
    assert last.hours_out_temp_total == 9
    assert last.hours_out_temp_7d == 7
    assert last.crit_alerts_total == 9
    assert last.max_deviation_total == 9
    assert last.mean_daily_max_deviation == 5


@pytest.mark.parametrize(
    "corruption",
    ["gap", "duplicate", "nan", "inf", "negative", "hours", "age", "passport", "label"],
)
def test_reject_invalid_daily_history(training_data, corruption):
    data = training_data.copy()
    if corruption == "gap":
        data = data.drop(index=2)
    elif corruption == "duplicate":
        data = pd.concat([data, data.iloc[:1]])
    elif corruption == "nan":
        data.loc[0, "milk_fat"] = np.nan
    elif corruption == "inf":
        data.loc[0, "hours_out_temp"] = np.inf
    elif corruption == "negative":
        data.loc[0, "crit_alerts"] = -1
    elif corruption == "hours":
        data.loc[0, "hours_out_temp"] = 25
    elif corruption == "age":
        data.loc[0, "age_days"] = 4
    elif corruption == "passport":
        data.loc[0, "initial_mass"] += 1
    elif corruption == "label":
        data.loc[0, "risk_level"] = "unknown"
    with pytest.raises(ValueError):
        build_features(data, training=True)
