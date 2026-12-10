"""One shared, causal feature calculation for training and serving."""

import numpy as np
import pandas as pd

RISK_LEVELS = ["low", "medium", "high"]
SCHEMA_VERSION = 1
DAILY_COLUMNS = [
    "batch_id",
    "started_at",
    "date",
    "age_days",
    "period_no",
    "hours_out_temp",
    "hours_out_rh",
    "max_deviation",
    "crit_alerts",
    "milk_fat",
    "milk_protein",
    "milk_acidity",
    "initial_mass",
    "mass_loss_pct",
]
FEATURES = [
    "age_days",
    "period_no",
    "hours_out_temp_total",
    "hours_out_rh_total",
    "crit_alerts_total",
    "max_deviation_total",
    "mean_daily_max_deviation",
    "hours_out_temp_7d",
    "hours_out_rh_7d",
    "milk_fat",
    "milk_protein",
    "milk_acidity",
    "initial_mass",
    "mass_loss_pct",
]
LABELS = {
    "age_days": "Возраст партии, суток",
    "period_no": "Период созревания",
    "hours_out_temp_total": "Часы вне диапазона температуры за всю историю",
    "hours_out_rh_total": "Часы вне диапазона влажности за всю историю",
    "crit_alerts_total": "Критические оповещения за всю историю",
    "max_deviation_total": "Максимальное отклонение температуры, °C",
    "mean_daily_max_deviation": "Средний суточный максимум отклонения температуры, °C",
    "hours_out_temp_7d": "Часы вне диапазона температуры за 7 суток",
    "hours_out_rh_7d": "Часы вне диапазона влажности за 7 суток",
    "milk_fat": "Жирность молока, %",
    "milk_protein": "Белок молока, %",
    "milk_acidity": "Кислотность молока, °Т",
    "initial_mass": "Начальная масса, кг",
    "mass_loss_pct": "Потеря массы, %",
}
UNITS = {
    "age_days": "сут.",
    "period_no": "",
    "hours_out_temp_total": "ч",
    "hours_out_rh_total": "ч",
    "crit_alerts_total": "шт.",
    "max_deviation_total": "°C",
    "mean_daily_max_deviation": "°C",
    "hours_out_temp_7d": "ч",
    "hours_out_rh_7d": "ч",
    "milk_fat": "%",
    "milk_protein": "%",
    "milk_acidity": "°Т",
    "initial_mass": "кг",
    "mass_loss_pct": "%",
}


def validate_daily(frame: pd.DataFrame, training: bool = False) -> pd.DataFrame:
    required = DAILY_COLUMNS + (["ready_age_days", "risk_level"] if training else [])
    missing = sorted(set(required) - set(frame.columns))
    if missing:
        raise ValueError(f"Отсутствуют колонки: {', '.join(missing)}")
    if frame.empty:
        raise ValueError("Нет суточных признаков")
    data = frame[required].copy()
    for col in ["started_at", "date"]:
        data[col] = pd.to_datetime(data[col], errors="raise", utc=True)
        if data[col].isna().any():
            raise ValueError(f"Пустая дата: {col}")
        data[col] = data[col].dt.normalize()
    numeric = [c for c in required if c not in ["date", "started_at", "risk_level"]]
    for col in numeric:
        data[col] = pd.to_numeric(data[col], errors="raise")
    if not np.isfinite(data[numeric].to_numpy(dtype=float)).all():
        raise ValueError("Числа должны быть конечными и не пустыми")
    for col in ["batch_id", "age_days", "period_no", "crit_alerts"]:
        if (data[col] % 1 != 0).any():
            raise ValueError(f"Ожидаются целые значения: {col}")
    if (data[["batch_id", "age_days", "initial_mass"]] <= 0).any().any():
        raise ValueError("ID, возраст и начальная масса должны быть положительными")
    if not data["period_no"].isin([1, 2, 3]).all():
        raise ValueError("period_no должен быть 1, 2 или 3")
    for col in ["hours_out_temp", "hours_out_rh"]:
        if not data[col].between(0, 24).all():
            raise ValueError(f"{col} должен быть в диапазоне 0..24")
    if (
        (
            data[
                [
                    "max_deviation",
                    "crit_alerts",
                    "milk_fat",
                    "milk_protein",
                    "milk_acidity",
                    "mass_loss_pct",
                ]
            ]
            < 0
        )
        .any()
        .any()
    ):
        raise ValueError("Отрицательные значения признаков")
    if (data["mass_loss_pct"] > 100).any():
        raise ValueError("Потеря массы больше 100 %")
    if data.duplicated(["batch_id", "date"]).any():
        raise ValueError("Повтор суточной записи (batch_id, date)")
    if not ((data["date"] - data["started_at"]).dt.days == data["age_days"]).all():
        raise ValueError("age_days не совпадает с date - started_at")
    data = data.sort_values(["batch_id", "date"]).reset_index(drop=True)
    constant = ["started_at", "initial_mass", "milk_fat", "milk_protein", "milk_acidity"]
    for _, batch in data.groupby("batch_id", sort=False):
        if batch[constant].nunique().gt(1).any():
            raise ValueError("Паспорт партии изменяется внутри истории")
        if batch["age_days"].iloc[0] != 1 or not batch["age_days"].diff().iloc[1:].eq(1).all():
            raise ValueError("Нужна полная ежедневная история начиная с возраста 1 сутки")
        if training:
            if batch[["ready_age_days", "risk_level"]].nunique().ne(1).any():
                raise ValueError("Метки партии должны быть постоянными")
    if training:
        if not data["risk_level"].isin(RISK_LEVELS).all():
            raise ValueError("Неизвестный класс риска")
        if (data["ready_age_days"] <= 0).any():
            raise ValueError("Срок созревания должен быть положительным")
    return data


def build_features(frame: pd.DataFrame, training: bool = False) -> pd.DataFrame:
    data = validate_daily(frame, training=training)
    groups = data.groupby("batch_id", sort=False)
    for source, target in [
        ("hours_out_temp", "hours_out_temp_total"),
        ("hours_out_rh", "hours_out_rh_total"),
        ("crit_alerts", "crit_alerts_total"),
    ]:
        data[target] = groups[source].cumsum()
    data["max_deviation_total"] = groups["max_deviation"].cummax()
    data["mean_daily_max_deviation"] = groups["max_deviation"].cumsum() / data["age_days"]
    for source in ["hours_out_temp", "hours_out_rh"]:
        data[source + "_7d"] = groups[source].transform(lambda s: s.rolling(7, min_periods=1).sum())
    return data
