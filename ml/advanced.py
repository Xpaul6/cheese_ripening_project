"""Offline ensemble training with separate fit, probability, interval and test batches."""

import argparse
import hashlib
import importlib.metadata
import json
from datetime import UTC, datetime
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from lightgbm import LGBMClassifier, LGBMRegressor
from sklearn.model_selection import train_test_split

from ml.advanced_features import ADVANCED_FEATURES, build_advanced_features
from ml.directional_features import DIRECTIONAL_FEATURES, build_directional_features
from ml.ensemble import RegressionEnsemble, RiskEnsemble, conformal_radius
from ml.evaluation import evaluate
from ml.features import RISK_LEVELS
from ml.train import git_revision
from ml.tuning import batch_weights, tune_parameters


def train_advanced(
    csv_path,
    output=None,
    *,
    seed=42,
    members=5,
    n_estimators=300,
    tune=False,
    reference_info=None,
    feature_schema=2,
):
    if feature_schema not in (2, 3):
        raise ValueError("feature_schema должен быть 2 или 3")
    features = DIRECTIONAL_FEATURES if feature_schema == 3 else ADVANCED_FEATURES
    builder = build_directional_features if feature_schema == 3 else build_advanced_features
    csv_path = Path(csv_path)
    output = Path(output) if output is not None else None
    if output is not None and output.exists():
        raise FileExistsError(f"Каталог модели уже существует: {output}")
    if not 2 <= members <= 10:
        raise ValueError("Нужно от 2 до 10 участников ансамбля")
    data_hash = hashlib.sha256(csv_path.read_bytes()).hexdigest()
    frame = builder(pd.read_csv(csv_path), training=True)
    latest = frame.groupby("batch_id").tail(1)
    if (latest.age_days < np.ceil(latest.ready_age_days)).any():
        raise ValueError("Нужны завершённые партии")
    batches = frame.groupby("batch_id").risk_level.first()
    if len(batches) < 90 or set(batches) != set(RISK_LEVELS) or batches.value_counts().min() < 15:
        raise ValueError("Нужно минимум 90 партий и 15 партий каждого риска")
    if reference_info is not None:
        reference = json.loads(Path(reference_info).read_text(encoding="utf-8"))
        if reference["data_sha256"] != data_hash:
            raise ValueError("Данные не совпадают с эталонной версией")
        outer_train = np.asarray(reference["split"]["train_batch_ids"])
        test = np.asarray(reference["split"]["test_batch_ids"])
        if (
            set(outer_train) & set(test)
            or set(outer_train) | set(test) != set(batches.index)
            or len(outer_train) + len(test) != len(batches)
        ):
            raise ValueError("Некорректный split эталонной версии")
    else:
        outer_train, test = train_test_split(
            batches.index.to_numpy(), test_size=0.2, stratify=batches, random_state=seed
        )
    fit, calibration = train_test_split(
        outer_train, test_size=0.25, stratify=batches.loc[outer_train], random_state=seed + 1
    )
    probability, interval = train_test_split(
        calibration, test_size=0.5, stratify=batches.loc[calibration], random_state=seed + 2
    )
    # Reuse all partitions, not just the outer split. Sorting IDs in model_info
    # changes sklearn's input order and would otherwise silently change fit rows.
    if reference_info is not None and "fit_batch_ids" in reference["split"]:
        fit, probability, interval = (
            np.asarray(reference["split"][f"{name}_batch_ids"])
            for name in ("fit", "probability", "interval")
        )
        parts = [set(map(int, ids)) for ids in (fit, probability, interval)]
        if (
            set.union(*parts) != set(outer_train)
            or sum(map(len, parts)) != len(outer_train)
            or any(len(ids) != len(set(ids)) for ids in (fit, probability, interval))
        ):
            raise ValueError("Некорректные внутренние split эталонной версии")
    eligible = frame[frame.age_days.between(7, 42) & (frame.age_days < frame.ready_age_days)]
    rows = {
        name: eligible[eligible.batch_id.isin(ids)]
        for name, ids in [
            ("fit", fit),
            ("probability", probability),
            ("interval", interval),
            ("test", test),
        ]
    }
    for name, selected in rows.items():
        if (
            selected.batch_id.nunique()
            != {
                "fit": len(fit),
                "probability": len(probability),
                "interval": len(interval),
                "test": len(test),
            }[name]
        ):
            raise ValueError(f"Не хватает истории в split {name}")
        if len(selected[selected.age_days == 30]) != selected.batch_id.nunique():
            raise ValueError("Для каждой партии нужен снимок возраста 30 суток")
    params = dict(
        n_estimators=n_estimators,
        learning_rate=0.035,
        num_leaves=15,
        min_child_samples=40,
        reg_lambda=4,
        n_jobs=1,
        verbosity=-1,
        deterministic=True,
        force_col_wise=True,
        random_state=seed,
    )
    reg_params, cls_params, tuning = params, params, None
    if tune:
        reg_params, cls_params, tuning = tune_parameters(
            rows["fit"], params, seed=seed, feature_names=features
        )
    regressors, classifiers = [], []
    training = rows["fit"]
    weights = batch_weights(training)
    for member in range(members):
        settings = dict(
            random_state=seed + 101 * member,
            feature_fraction=0.85,
            bagging_fraction=0.9,
            bagging_freq=1,
        )
        regressor = LGBMRegressor(**{**reg_params, **settings})
        classifier = LGBMClassifier(objective="multiclass", **{**cls_params, **settings})
        regressor.fit(training[features], training.ready_age_days, sample_weight=weights)
        classifier.fit(training[features], training.risk_level, sample_weight=weights)
        regressors.append(regressor)
        classifiers.append(classifier)
        print(f"Ensemble member {member + 1}/{members} trained", flush=True)
    regressor, classifier = RegressionEnsemble(regressors), RiskEnsemble(classifiers)
    calibration_report = classifier.calibrate(
        rows["probability"][features],
        rows["probability"].risk_level,
        batch_weights(rows["probability"]),
    )
    errors = rows["interval"][["batch_id"]].copy()
    errors["error"] = abs(
        regressor.predict(rows["interval"][features]) - rows["interval"].ready_age_days.to_numpy()
    )
    # One maximum residual per batch gives simultaneous coverage across ages 7..42.
    radius = conformal_radius(errors.groupby("batch_id").error.max().to_numpy())
    report = evaluate(rows["test"], regressor, classifier, features, radius)
    # Same fit rows: ablation separates ensemble benefit from extra features.
    single = evaluate(rows["test"], regressors[0], classifiers[0], features)
    timestamp = datetime.now(UTC)
    version = timestamp.strftime("%Y%m%dT%H%M%S%fZ") + "-" + git_revision()
    output = output or Path("ml/artifacts") / version
    info = {
        "version": version,
        "trained_at": timestamp.isoformat(),
        "pipeline": "calibrated_ensemble",
        "feature_schema_version": feature_schema,
        "features": features,
        "risk_levels": RISK_LEVELS,
        "seed": seed,
        "ensemble_members": members,
        "ensemble_settings": {
            "seed_step": 101,
            "feature_fraction": 0.85,
            "bagging_fraction": 0.9,
            "bagging_freq": 1,
        },
        "model_params": {"regressor": reg_params, "classifier": cls_params},
        "tuning": tuning,
        "metrics": {
            **report["by_age"]["30"],
            "mae_all_ages_batch_mean": report["mae_all_ages_batch_mean"],
        },
        "evaluation": report,
        "single_member_ablation": single,
        "evaluation_age_days": 30,
        "training_age_range": [7, 42],
        "calibration": calibration_report,
        "uncertainty": {
            "method": "split_conformal_max_residual_per_batch",
            "confidence": 0.9,
            "radius_days": radius,
            "scope": "simultaneous_ages_7_42",
            "calibration_batches": len(interval),
        },
        "split": {
            "train_batch_ids": sorted(map(int, outer_train)),
            "fit_batch_ids": sorted(map(int, fit)),
            "probability_batch_ids": sorted(map(int, probability)),
            "interval_batch_ids": sorted(map(int, interval)),
            "test_batch_ids": sorted(map(int, test)),
            "train_rows": len(training),
            "test_snapshots": len(test),
        },
        "data_sha256": data_hash,
        "dependencies": {
            name: importlib.metadata.version(name)
            for name in ["numpy", "pandas", "scikit-learn", "lightgbm", "shap", "joblib"]
        },
        "limitations": [
            "Синтетика не подтверждает качество на реальном производстве.",
            "Интервал оценивается по отдельным партиям и требует сопоставимого распределения.",
            "Калибровка вероятностей действует для распределения синтетического генератора.",
            "SHAP объясняет логарифм отношения P(high)/P(low) ансамбля после калибровки.",
        ],
    }
    output.mkdir(parents=True, exist_ok=False)
    joblib.dump(
        {
            "regressor": regressor,
            "classifier": classifier,
            "features": features,
            "feature_schema_version": feature_schema,
        },
        output / "models.joblib",
    )
    (output / "model_info.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data/batches.csv"))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--members", type=int, default=5)
    parser.add_argument("--n-estimators", type=int, default=300)
    parser.add_argument("--tune", action="store_true")
    parser.add_argument("--reference-info", type=Path)
    parser.add_argument("--feature-schema", type=int, choices=[2, 3], default=2)
    args = parser.parse_args()
    output = train_advanced(
        args.data,
        args.output,
        seed=args.seed,
        members=args.members,
        n_estimators=args.n_estimators,
        tune=args.tune,
        reference_info=args.reference_info,
        feature_schema=args.feature_schema,
    )
    print(f"Model saved to {output}")
    print(
        json.dumps(
            json.loads((output / "model_info.json").read_text(encoding="utf-8"))["metrics"],
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
