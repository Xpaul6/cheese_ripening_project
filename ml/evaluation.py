"""Batch-level error, discrimination, calibration and interval diagnostics."""

import numpy as np
from sklearn.metrics import confusion_matrix, f1_score, log_loss, mean_absolute_error

from ml.features import RISK_LEVELS


def metrics(rows, regressor, classifier, features, radius=None):
    age = regressor.predict(rows[features])
    probabilities = classifier.predict_proba(rows[features])
    predicted = classifier.classes_[probabilities.argmax(axis=1)]
    truth = rows.risk_level.to_numpy()
    onehot = (truth[:, None] == classifier.classes_[None, :]).astype(float)
    correct = (predicted == truth).astype(float)
    confidence = probabilities.max(axis=1)
    ece = 0.0
    bins = np.minimum((confidence * 10).astype(int), 9)
    for index in range(10):
        mask = bins == index
        if mask.any():
            ece += float(mask.mean() * abs(correct[mask].mean() - confidence[mask].mean()))
    errors = abs(age - rows.ready_age_days.to_numpy())
    result = {
        "batches": int(rows.batch_id.nunique()),
        "mae_days": float(mean_absolute_error(rows.ready_age_days, age)),
        "p90_absolute_error_days": float(np.quantile(errors, 0.9)),
        "macro_f1": float(
            f1_score(truth, predicted, labels=RISK_LEVELS, average="macro", zero_division=0)
        ),
        "log_loss": float(log_loss(truth, probabilities, labels=classifier.classes_)),
        "brier_multiclass": float(np.square(probabilities - onehot).sum(axis=1).mean()),
        "ece_10_bins": ece,
        "confusion_matrix": confusion_matrix(truth, predicted, labels=RISK_LEVELS).tolist(),
        "confusion_matrix_labels": RISK_LEVELS,
    }
    if radius is not None:
        result["interval_coverage"] = float((errors <= radius).mean())
        result["interval_width_days"] = float(2 * radius)
    return result


def evaluate(rows, regressor, classifier, features, radius=None):
    by_age = {
        str(age): metrics(selected, regressor, classifier, features, radius)
        for age in [7, 14, 21, 30, 42]
        if not (selected := rows[rows.age_days == age]).empty
    }
    errors = rows[["batch_id"]].copy()
    errors["error"] = abs(regressor.predict(rows[features]) - rows.ready_age_days.to_numpy())
    result = {
        "by_age": by_age,
        "mae_all_ages_batch_mean": float(errors.groupby("batch_id").error.mean().mean()),
    }
    if radius is not None:
        result["simultaneous_batch_coverage_ages_7_42"] = float(
            (errors.groupby("batch_id").error.max() <= radius).mean()
        )
    return result
