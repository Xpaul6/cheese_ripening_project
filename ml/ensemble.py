"""Serializable tree ensembles; calibrated mean logits keep SHAP additive."""

import numpy as np
from sklearn.metrics import log_loss


def softmax(logits):
    values = np.asarray(logits, dtype=float)
    values = np.exp(values - values.max(axis=1, keepdims=True))
    return values / values.sum(axis=1, keepdims=True)


class RegressionEnsemble:
    def __init__(self, models):
        self.models = models

    def predict(self, features):
        return np.mean([model.predict(features) for model in self.models], axis=0)


class RiskEnsemble:
    def __init__(self, models, temperature=1.0):
        self.models = models
        self.temperature = temperature
        self.classes_ = models[0].classes_
        if any(not np.array_equal(model.classes_, self.classes_) for model in models):
            raise ValueError("Class ordering differs between ensemble members")

    def predict(self, features, raw_score=False):
        logits = (
            np.mean([model.predict(features, raw_score=True) for model in self.models], axis=0)
            / self.temperature
        )
        return logits if raw_score else self.classes_[np.argmax(logits, axis=1)]

    def predict_proba(self, features):
        return softmax(self.predict(features, raw_score=True))

    def calibrate(self, features, labels, sample_weight=None):
        self.temperature = 1.0
        logits = self.predict(features, raw_score=True)
        # Fixed bounded search includes T=1. Test batches never enter this search.
        candidates = np.unique(np.r_[1.0, np.geomspace(0.5, 10.0, 121)])
        losses = [
            log_loss(labels, softmax(logits / t), labels=self.classes_, sample_weight=sample_weight)
            for t in candidates
        ]
        self.temperature = float(candidates[np.argmin(losses)])
        return {
            "temperature": self.temperature,
            "uncalibrated_log_loss": float(losses[np.flatnonzero(candidates == 1)[0]]),
            "calibrated_log_loss": float(min(losses)),
        }


def conformal_radius(batch_scores, confidence=0.9):
    """Finite-sample rank over independent batch scores, not correlated daily rows."""
    scores = np.asarray(batch_scores, dtype=float)
    if not 0 < confidence < 1 or len(scores) == 0 or not np.isfinite(scores).all():
        raise ValueError("Invalid conformal scores or confidence")
    rank = int(np.ceil((len(scores) + 1) * confidence))
    if rank > len(scores):
        raise ValueError("Too few calibration batches for requested confidence")
    return float(np.sort(scores)[rank - 1])
