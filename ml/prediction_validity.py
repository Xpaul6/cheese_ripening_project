"""Model-time domain checks and calendar projection of calibrated age bounds."""

import math
from datetime import timedelta


def validity_fields(info, age, predicted_age, today):
    limits = info.get("training_age_range")
    if (
        not isinstance(limits, list)
        or len(limits) != 2
        or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in limits)
        or limits[0] > limits[1]
    ):
        return dict(
            validity="unknown", validity_reasons=["missing_age_domain"], ready_date_interval=None
        )
    if not limits[0] <= age <= limits[1]:
        return dict(
            validity="out_of_domain",
            validity_reasons=["age_outside_training_range"],
            ready_date_interval=None,
        )
    result = dict(validity="in_domain", validity_reasons=[], ready_date_interval=None)
    uncertainty = info.get("uncertainty", {})
    radius = uncertainty.get("radius_days")
    confidence = uncertainty.get("confidence")
    if (
        uncertainty.get("method") != "split_conformal_max_residual_per_batch"
        or uncertainty.get("scope") != "simultaneous_ages_7_42"
        or not 7 <= age <= 42
        or not isinstance(radius, (int, float))
        or not math.isfinite(radius)
        or radius < 0
        or not isinstance(confidence, (int, float))
        or not 0 < confidence < 1
    ):
        return result
    result["ready_date_interval"] = {
        "lower": (
            today + timedelta(days=max(0, math.ceil(predicted_age - radius) - int(age)))
        ).isoformat(),
        "upper": (
            today + timedelta(days=max(0, math.ceil(predicted_age + radius) - int(age)))
        ).isoformat(),
        "confidence": confidence,
        "method": uncertainty["method"],
        "scope": uncertainty["scope"],
    }
    return result
