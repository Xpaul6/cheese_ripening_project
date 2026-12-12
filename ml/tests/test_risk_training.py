import numpy as np
import pytest

from ml.promotion import assess, paired_f1_interval
from ml.risk_training import select_parameters


def test_paired_bootstrap_detects_clear_gain():
    truth = np.array(["low", "medium", "high"] * 50)
    interval = paired_f1_interval(truth, truth, np.array(["low"] * 150), repeats=50)
    assert 0 < interval[0] <= interval[1]


def test_paired_bootstrap_identical_predictions():
    truth = np.array(["low", "medium", "high"] * 20)
    assert paired_f1_interval(truth, truth, truth, repeats=20) == [0, 0]


@pytest.mark.parametrize("floor", [0, -0.1, 1.1, float("nan")])
def test_invalid_high_recall_floor_rejected_before_training(floor):
    with pytest.raises(ValueError, match="high_recall_floor"):
        select_parameters(None, {}, high_recall_floor=floor)


def test_high_risk_regression_at_late_age_blocks_promotion():
    import copy

    metric = {
        "macro_f1": 0.8,
        "log_loss": 0.3,
        "brier_multiclass": 0.2,
        "confusion_matrix": [[100, 0, 0], [0, 100, 0], [0, 5, 95]],
        "confusion_matrix_labels": ["low", "medium", "high"],
    }
    reference = {"by_age": {age: copy.deepcopy(metric) for age in ["7", "14", "21", "30", "42"]}}
    candidate = copy.deepcopy(reference)
    candidate["by_age"]["30"]["macro_f1"] = 0.85
    candidate["by_age"]["42"]["confusion_matrix"][2] = [0, 10, 90]
    checks = assess(candidate, reference, [0.01, 0.04])
    assert checks["macro_f1_gain"]
    assert checks["high_recall"]
    assert not checks["all_ages_high_recall"]
