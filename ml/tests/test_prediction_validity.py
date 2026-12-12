from datetime import date

import pytest

from ml.prediction_validity import validity_fields

INFO = {
    "training_age_range": [7, 42],
    "uncertainty": {
        "radius_days": 7.12,
        "confidence": 0.9,
        "method": "split_conformal_max_residual_per_batch",
        "scope": "simultaneous_ages_7_42",
    },
}


@pytest.mark.parametrize("age", [1, 6, 43, 100])
def test_no_calibrated_interval_outside_age_domain(age):
    result = validity_fields(INFO, age, 55, date(2026, 12, 12))
    assert result["validity"] == "out_of_domain"
    assert result["ready_date_interval"] is None


def test_unknown_domain_is_not_claimed_valid():
    assert validity_fields({}, 30, 55, date(2026, 12, 12))["validity"] == "unknown"


def test_calendar_interval_ceil_and_clipping():
    result = validity_fields(INFO, 42, 43.1, date(2026, 12, 12))
    band = result["ready_date_interval"]
    assert result["validity"] == "in_domain"
    assert band["lower"] == "2026-12-12"
    assert band["upper"] == "2026-12-21"


def test_legacy_model_can_be_in_domain_without_calibrated_interval():
    result = validity_fields({"training_age_range": [7, 42]}, 30, 55, date(2026, 12, 12))
    assert result["validity"] == "in_domain"
    assert result["ready_date_interval"] is None
