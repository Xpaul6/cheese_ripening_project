"""Schema 3: signed exposure history, never inferred from unsigned legacy rows."""

import numpy as np
import pandas as pd

from ml.advanced_features import (
    ADVANCED_FEATURES,
    ADVANCED_LABELS,
    ADVANCED_UNITS,
    build_advanced_features,
)

SCHEMA_VERSION = 3
DAILY_DIRECTIONAL = [
    "hours_hot",
    "hours_cold",
    "hours_dry",
    "hours_wet",
    "degree_hours_hot",
    "degree_hours_cold",
    "rh_point_hours_dry",
    "rh_point_hours_wet",
]
NAMES = [
    "Перегрев",
    "Переохлаждение",
    "Пересушивание",
    "Переувлажнение",
    "Доза перегрева",
    "Доза переохлаждения",
    "Доза пересушивания",
    "Доза переувлажнения",
]
BASE_UNITS = ["ч"] * 4 + ["°C·ч"] * 2 + ["п.п. RH·ч"] * 2
DIRECTIONAL_FEATURES = ADVANCED_FEATURES + [
    f"{name}_{suffix}" for name in DAILY_DIRECTIONAL for suffix in ("total", "daily_mean", "7d")
]
DIRECTIONAL_LABELS = dict(ADVANCED_LABELS)
DIRECTIONAL_UNITS = dict(ADVANCED_UNITS)
for name, label, unit in zip(DAILY_DIRECTIONAL, NAMES, BASE_UNITS):
    for suffix, description in [
        ("total", "за всё время"),
        ("daily_mean", "в среднем за сутки"),
        ("7d", "за 7 суток"),
    ]:
        DIRECTIONAL_LABELS[f"{name}_{suffix}"] = f"{label}: {description}"
        DIRECTIONAL_UNITS[f"{name}_{suffix}"] = unit + ("/сут." if suffix == "daily_mean" else "")


def build_directional_features(frame, training=False):
    missing = set(DAILY_DIRECTIONAL) - set(frame.columns)
    if missing:
        raise ValueError("Нужна полная направленная история v3: " + ", ".join(sorted(missing)))
    data = build_advanced_features(frame, training=training)
    directions = frame[["batch_id", "date", *DAILY_DIRECTIONAL]].copy()
    directions["date"] = pd.to_datetime(directions.date, utc=True).dt.normalize()
    directions["batch_id"] = pd.to_numeric(directions.batch_id, errors="raise")
    for name in DAILY_DIRECTIONAL:
        directions[name] = pd.to_numeric(directions[name], errors="raise")
    values = directions[DAILY_DIRECTIONAL].to_numpy(dtype=float)
    if not np.isfinite(values).all() or (values < 0).any():
        raise ValueError("Нужна полная направленная история v3: конечные неотрицательные значения")
    if directions[DAILY_DIRECTIONAL[:4]].gt(24).any().any():
        raise ValueError("Направленные часы должны быть в диапазоне 0..24")
    data = data.merge(directions, on=["batch_id", "date"], validate="one_to_one", sort=False)
    groups = data.groupby("batch_id", sort=False)
    for name in DAILY_DIRECTIONAL:
        data[f"{name}_total"] = groups[name].cumsum()
        data[f"{name}_daily_mean"] = data[f"{name}_total"] / data.age_days
        data[f"{name}_7d"] = groups[name].transform(lambda s: s.rolling(7, min_periods=1).sum())
    return data
