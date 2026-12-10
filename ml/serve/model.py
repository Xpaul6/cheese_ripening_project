"""Load a trusted local artifact and explain the high-vs-low risk margin."""

import json
import math
from datetime import datetime, timedelta
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import shap

from ml.features import FEATURES, LABELS, RISK_LEVELS, SCHEMA_VERSION, UNITS, build_features


class PredictionModel:
    def __init__(self, directory: Path):
        self.info = json.loads((directory / "model_info.json").read_text(encoding="utf-8"))
        bundle = joblib.load(directory / "models.joblib")
        if (
            bundle["features"] != FEATURES
            or self.info["features"] != FEATURES
            or bundle["feature_schema_version"] != SCHEMA_VERSION
            or self.info["feature_schema_version"] != SCHEMA_VERSION
        ):
            raise ValueError("Несовместимая версия признаков; требуется переобучение")
        self.regressor = bundle["regressor"]
        self.classifier = bundle["classifier"]
        self.classes = list(self.classifier.classes_)
        if set(self.classes) != set(RISK_LEVELS):
            raise ValueError("В модели должны быть все три класса риска")
        self.explainer = shap.TreeExplainer(
            self.classifier, feature_perturbation="tree_path_dependent", model_output="raw"
        )

    def risk_impacts(self, features: pd.DataFrame) -> np.ndarray:
        values = self.explainer.shap_values(features)
        if isinstance(values, list):
            values = np.stack(values, axis=-1)
        # Difference of additive raw margins explains log(P(high) / P(low)).
        return values[:, :, self.classes.index("high")] - values[:, :, self.classes.index("low")]

    def predict(self, daily: pd.DataFrame, now: datetime, batch_ids: list[int]) -> list[dict]:
        now_ts = pd.Timestamp(now)
        if now_ts.tzinfo is None:
            raise ValueError("Модельное время должно содержать часовой пояс")
        now_ts = now_ts.tz_convert("UTC")
        daily = daily[pd.to_datetime(daily["date"], utc=True) <= now_ts.normalize()]
        data = build_features(daily).groupby("batch_id", sort=False).tail(1).set_index("batch_id")
        missing = sorted(set(batch_ids) - set(data.index))
        if missing:
            raise KeyError(tuple(missing))
        data = data.loc[batch_ids]
        if not data["date"].eq(now_ts.normalize()).all():
            raise ValueError("Суточные признаки отстают от модельной даты; обновите витрину")
        features = data[FEATURES]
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
                    "feature": FEATURES[idx],
                    "label": LABELS[FEATURES[idx]],
                    "impact": impact,
                    "value": float(features.iloc[i, idx]),
                    "unit": UNITS[FEATURES[idx]],
                }
                if impact != 0:
                    factor["direction"] = "increases_risk" if impact > 0 else "decreases_risk"
                factors.append(factor)
            result.append(
                {
                    "batch_id": batch_id,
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
