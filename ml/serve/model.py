"""Load a trusted local artifact and explain the high-vs-low risk margin."""

import json
import math
import os
from datetime import datetime, timedelta
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import shap

from ml.advanced_features import (
    ADVANCED_FEATURES,
    ADVANCED_LABELS,
    ADVANCED_UNITS,
    build_advanced_features,
)
from ml.artifact_manifest import verify_manifest
from ml.directional_features import (
    DIRECTIONAL_FEATURES,
    DIRECTIONAL_LABELS,
    DIRECTIONAL_UNITS,
    build_directional_features,
)
from ml.ensemble import RiskEnsemble
from ml.features import FEATURES, LABELS, RISK_LEVELS, UNITS, build_features
from ml.prediction_validity import validity_fields


class PredictionModel:
    def __init__(self, directory: Path):
        mode = os.getenv("ML_ARTIFACT_MODE", "demo")
        if mode not in ("demo", "approved"):
            raise ValueError("ML_ARTIFACT_MODE must be demo or approved")
        if mode == "approved":
            verify_manifest(directory)
        self.info = json.loads((directory / "model_info.json").read_text(encoding="utf-8"))
        bundle = joblib.load(directory / "models.joblib")
        schema = bundle["feature_schema_version"]
        schemas = {
            1: (FEATURES, build_features, LABELS, UNITS),
            2: (ADVANCED_FEATURES, build_advanced_features, ADVANCED_LABELS, ADVANCED_UNITS),
            3: (
                DIRECTIONAL_FEATURES,
                build_directional_features,
                DIRECTIONAL_LABELS,
                DIRECTIONAL_UNITS,
            ),
        }
        if schema not in schemas:
            raise ValueError("Несовместимая версия признаков; требуется переобучение")
        self.features, self.build_features, self.labels, self.units = schemas[schema]
        if (
            bundle["features"] != self.features
            or self.info["features"] != self.features
            or self.info["feature_schema_version"] != schema
        ):
            raise ValueError("Несовместимая версия признаков; требуется переобучение")
        self.regressor = bundle["regressor"]
        self.classifier = bundle["classifier"]
        self.classes = list(self.classifier.classes_)
        if set(self.classes) != set(RISK_LEVELS):
            raise ValueError("В модели должны быть все три класса риска")
        models = (
            self.classifier.models
            if isinstance(self.classifier, RiskEnsemble)
            else [self.classifier]
        )
        self.explainers = [
            shap.TreeExplainer(
                model, feature_perturbation="tree_path_dependent", model_output="raw"
            )
            for model in models
        ]
        self.explainer = self.explainers[0]

    def risk_impacts(self, features: pd.DataFrame) -> np.ndarray:
        impacts = []
        for explainer in self.explainers:
            values = explainer.shap_values(features)
            if isinstance(values, list):
                values = np.stack(values, axis=-1)
            impacts.append(
                values[:, :, self.classes.index("high")] - values[:, :, self.classes.index("low")]
            )
        # Mean raw margins / T exactly matches the deployed calibrated ensemble.
        temperature = (
            self.classifier.temperature if isinstance(self.classifier, RiskEnsemble) else 1
        )
        return np.mean(impacts, axis=0) / temperature

    def predict(self, daily: pd.DataFrame, now: datetime, batch_ids: list[int]) -> list[dict]:
        now_ts = pd.Timestamp(now)
        if now_ts.tzinfo is None:
            raise ValueError("Модельное время должно содержать часовой пояс")
        now_ts = now_ts.tz_convert("UTC")
        daily = daily[pd.to_datetime(daily["date"], utc=True) <= now_ts.normalize()]
        data = (
            self.build_features(daily).groupby("batch_id", sort=False).tail(1).set_index("batch_id")
        )
        missing = sorted(set(batch_ids) - set(data.index))
        if missing:
            raise KeyError(tuple(missing))
        data = data.loc[batch_ids]
        if not data["date"].eq(now_ts.normalize()).all():
            raise ValueError("Суточные признаки отстают от модельной даты; обновите витрину")
        features = data[self.features]
        ages = self.regressor.predict(features)
        probabilities = self.classifier.predict_proba(features)
        impacts = self.risk_impacts(features)
        if not (
            np.isfinite(ages).all()
            and np.isfinite(probabilities).all()
            and np.isfinite(impacts).all()
        ):
            raise ValueError("Модель вернула некорректные числа")
        result = []
        for i, batch_id in enumerate(batch_ids):
            row = data.iloc[i]
            days_left = max(0, math.ceil(float(ages[i])) - int(row.age_days))
            factors = []
            for idx in np.argsort(-np.abs(impacts[i]), kind="stable")[:3]:
                impact = float(impacts[i, idx])
                factor = {
                    "feature": self.features[idx],
                    "label": self.labels[self.features[idx]],
                    "impact": impact,
                    "value": float(features.iloc[i, idx]),
                    "unit": self.units[self.features[idx]],
                }
                if impact != 0:
                    factor["direction"] = "increases_risk" if impact > 0 else "decreases_risk"
                factors.append(factor)
            result.append(
                {
                    "batch_id": batch_id,
                    **validity_fields(self.info, int(row.age_days), float(ages[i]), now_ts.date()),
                    "computed_at": now_ts.isoformat(),
                    "ready_date": (now_ts.date() + timedelta(days=days_left)).isoformat(),
                    "days_left": days_left,
                    "risk_level": self.classes[int(np.argmax(probabilities[i]))],
                    "probabilities": {
                        str(cls): float(probabilities[i, j]) for j, cls in enumerate(self.classes)
                    },
                    "top_factors": factors,
                }
            )
        return result
