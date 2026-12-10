"""Additional causal dynamics, derived from the same daily SQL/CSV contract."""

import numpy as np

from ml.features import FEATURES, LABELS, UNITS, build_features

SCHEMA_VERSION = 2
EXTRA_FEATURES = [
    "temp_daily_mean",
    "rh_daily_mean",
    "critical_daily_mean",
    "temp_std_7d",
    "rh_std_7d",
    "temp_trend_7d",
    "rh_trend_7d",
    "temp_mean_3d",
    "rh_mean_3d",
    "deviation_mean_7d",
    "critical_7d",
    "mass_loss_rate_7d",
    "mass_loss_per_day",
    "temp_rh_interaction",
    "fat_protein_ratio",
    "temp_mean_14d",
    "rh_mean_14d",
]
ADVANCED_FEATURES = FEATURES + EXTRA_FEATURES
ADVANCED_LABELS = {
    **LABELS,
    **dict(
        zip(
            EXTRA_FEATURES,
            [
                "Средние часы вне температуры за сутки",
                "Средние часы вне влажности за сутки",
                "Средние критические оповещения за сутки",
                "Изменчивость температуры за 7 суток",
                "Изменчивость влажности за 7 суток",
                "Изменение температурных отклонений за 7 суток",
                "Изменение отклонений влажности за 7 суток",
                "Средние часы вне температуры за 3 суток",
                "Средние часы вне влажности за 3 суток",
                "Среднее отклонение температуры за 7 суток",
                "Критические оповещения за 7 суток",
                "Скорость потери массы за 7 суток",
                "Средняя потеря массы за сутки",
                "Совместное воздействие температуры и влажности",
                "Отношение жирности к белку",
                "Средние часы вне температуры за 14 суток",
                "Средние часы вне влажности за 14 суток",
            ],
        )
    ),
}
ADVANCED_UNITS = {**UNITS, **dict.fromkeys(EXTRA_FEATURES, "")}
ADVANCED_UNITS.update(
    {
        **dict.fromkeys(
            [
                "temp_daily_mean",
                "rh_daily_mean",
                "temp_std_7d",
                "rh_std_7d",
                "temp_trend_7d",
                "rh_trend_7d",
                "temp_mean_3d",
                "rh_mean_3d",
                "temp_mean_14d",
                "rh_mean_14d",
            ],
            "ч/сут.",
        ),
        "mass_loss_rate_7d": "%/сут.",
        "mass_loss_per_day": "%/сут.",
        "deviation_mean_7d": "°C",
        "critical_7d": "шт.",
    }
)


def build_advanced_features(frame, training=False):
    data = build_features(frame, training=training)
    groups = data.groupby("batch_id", sort=False)
    for source, target in [
        ("hours_out_temp_total", "temp_daily_mean"),
        ("hours_out_rh_total", "rh_daily_mean"),
        ("crit_alerts_total", "critical_daily_mean"),
    ]:
        data[target] = data[source] / data.age_days
    for source, short in [("hours_out_temp", "temp"), ("hours_out_rh", "rh")]:
        for days in [3, 14]:
            data[f"{short}_mean_{days}d"] = groups[source].transform(
                lambda s: s.rolling(days, min_periods=1).mean()
            )
        data[f"{short}_std_7d"] = groups[source].transform(
            lambda s: s.rolling(7, min_periods=1).std(ddof=0)
        )
        recent = groups[source].transform(lambda s: s.rolling(7, min_periods=1).mean())
        previous = groups[source].transform(lambda s: s.shift(7).rolling(7, min_periods=1).mean())
        data[f"{short}_trend_7d"] = recent - previous.fillna(recent)
    data["deviation_mean_7d"] = groups.max_deviation.transform(
        lambda s: s.rolling(7, min_periods=1).mean()
    )
    data["critical_7d"] = groups.crit_alerts.transform(lambda s: s.rolling(7, min_periods=1).sum())
    previous_mass = groups.mass_loss_pct.shift(7)
    elapsed = np.minimum(7, data.age_days)
    data["mass_loss_rate_7d"] = (data.mass_loss_pct - previous_mass.fillna(0)) / elapsed
    data["mass_loss_per_day"] = data.mass_loss_pct / data.age_days
    data["temp_rh_interaction"] = data.temp_daily_mean * data.rh_daily_mean
    data["fat_protein_ratio"] = data.milk_fat / data.milk_protein.clip(lower=0.1)
    return data
