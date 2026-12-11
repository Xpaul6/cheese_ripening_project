import numpy as np

from ml.promotion import paired_f1_interval


def test_paired_bootstrap_detects_clear_gain():
    truth = np.array(["low", "medium", "high"] * 50)
    interval = paired_f1_interval(truth, truth, np.array(["low"] * 150), repeats=50)
    assert 0 < interval[0] <= interval[1]


def test_paired_bootstrap_identical_predictions():
    truth = np.array(["low", "medium", "high"] * 20)
    assert paired_f1_interval(truth, truth, truth, repeats=20) == [0, 0]
