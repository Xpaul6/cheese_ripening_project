"""Offline LightGBM training, batch-disjoint evaluation and versioned artifacts."""

import argparse
import hashlib
import importlib.metadata
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from lightgbm import LGBMClassifier, LGBMRegressor
from sklearn.metrics import confusion_matrix, f1_score, mean_absolute_error
from sklearn.model_selection import train_test_split

from ml.features import FEATURES, RISK_LEVELS, SCHEMA_VERSION, build_features
from ml.tuning import batch_weights, tune_parameters


def git_revision() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], stderr=subprocess.DEVNULL, text=True
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def train(
    csv_path: Path,
    output: Path | None = None,
    seed: int = 42,
    n_estimators: int = 160,
    evaluation_age: int = 30,
    tune: bool = False,
    cv_folds: int = 3,
    reference_info: Path | None = None,
) -> Path:
    if output is not None and output.exists():
        raise FileExistsError(f"Каталог модели уже существует: {output}")
    if not 7 <= evaluation_age <= 42:
        raise ValueError("Возраст оценки должен быть в диапазоне 7..42")
    raw_bytes = csv_path.read_bytes()
    data_hash = hashlib.sha256(raw_bytes).hexdigest()
    frame = build_features(pd.read_csv(csv_path), training=True)
    last_observed = frame.groupby("batch_id").tail(1)
    if (last_observed.age_days < np.ceil(last_observed.ready_age_days)).any():
        raise ValueError("Обучение требует завершённых партий с наблюдаемым итоговым сроком")
    batches = frame.groupby("batch_id")["risk_level"].first()
    if len(batches) < 30 or set(batches) != set(RISK_LEVELS) or batches.value_counts().min() < 5:
        raise ValueError("Для split нужны минимум 30 партий и минимум 5 партий каждого риска")
    reference = None
    if reference_info is not None:
        reference = json.loads(reference_info.read_text(encoding="utf-8"))
        if (
            reference["data_sha256"] != data_hash
            or reference["features"] != FEATURES
            or reference["feature_schema_version"] != SCHEMA_VERSION
            or reference["evaluation_age_days"] != evaluation_age
        ):
            raise ValueError(
                "Исходные данные, признаки или возраст оценки не совпадают с эталонной версией"
            )
        train_ids = np.asarray(reference["split"]["train_batch_ids"])
        test_ids = np.asarray(reference["split"]["test_batch_ids"])
        if (
            len(train_ids) == 0
            or len(test_ids) == 0
            or set(train_ids) & set(test_ids)
            or set(train_ids) | set(test_ids) != set(batches.index)
            or len(train_ids) + len(test_ids) != len(batches)
        ):
            raise ValueError("Некорректный split эталонной версии")
    else:
        train_ids, test_ids = train_test_split(
            batches.index.to_numpy(), test_size=0.2, random_state=seed, stratify=batches.to_numpy()
        )
    # Exclude finished batches and near-completion rows; feature whitelist excludes labels.
    eligible = frame[frame.age_days.between(7, 42) & (frame.age_days < frame.ready_age_days)]
    train_rows = eligible[eligible.batch_id.isin(train_ids)]
    test_rows = eligible[eligible.batch_id.isin(test_ids)]
    if set(train_rows.batch_id) != set(train_ids) or set(test_rows.batch_id) != set(test_ids):
        raise ValueError("Не у всех партий есть история в возрасте 7..42 суток")
    evaluation = test_rows[test_rows.age_days == evaluation_age].copy()
    if len(evaluation) != len(test_ids):
        raise ValueError("Для каждой тестовой партии нужна запись в возрасте оценки")
    params = dict(
        n_estimators=n_estimators,
        learning_rate=0.06,
        num_leaves=15,
        min_child_samples=15,
        random_state=seed,
        n_jobs=1,
        verbosity=-1,
        deterministic=True,
        force_col_wise=True,
    )
    regressor_params, classifier_params, tuning = params, params, None
    if tune:
        regressor_params, classifier_params, tuning = tune_parameters(
            train_rows, params, evaluation_age=evaluation_age, folds=cv_folds, seed=seed
        )
    regressor = LGBMRegressor(**regressor_params)
    classifier = LGBMClassifier(objective="multiclass", **classifier_params)
    # Every batch has equal total training weight despite different history lengths.
    weights = batch_weights(train_rows)
    regressor.fit(train_rows[FEATURES], train_rows.ready_age_days, sample_weight=weights)
    classifier.fit(train_rows[FEATURES], train_rows.risk_level, sample_weight=weights)
    predicted_age = regressor.predict(evaluation[FEATURES])
    predicted_risk = classifier.predict(evaluation[FEATURES])
    all_errors = test_rows[["batch_id"]].copy()
    all_errors["error"] = np.abs(regressor.predict(test_rows[FEATURES]) - test_rows.ready_age_days)
    batch_targets = train_rows.groupby("batch_id").first()
    baseline_age = float(batch_targets.ready_age_days.mean())
    baseline_risk = batch_targets.risk_level.mode().iloc[0]
    trained_at = datetime.now(UTC)
    version = trained_at.strftime("%Y%m%dT%H%M%S%fZ") + "-" + git_revision()
    output = output or Path("ml/artifacts") / version
    info = {
        "version": version,
        "trained_at": trained_at.isoformat(),
        "feature_schema_version": SCHEMA_VERSION,
        "features": FEATURES,
        "risk_levels": RISK_LEVELS,
        "metrics": {
            "mae_days": float(mean_absolute_error(evaluation.ready_age_days, predicted_age)),
            "mae_all_ages_batch_mean": float(all_errors.groupby("batch_id").error.mean().mean()),
            "macro_f1": float(
                f1_score(
                    evaluation.risk_level,
                    predicted_risk,
                    labels=RISK_LEVELS,
                    average="macro",
                    zero_division=0,
                )
            ),
            "confusion_matrix": confusion_matrix(
                evaluation.risk_level, predicted_risk, labels=RISK_LEVELS
            ).tolist(),
            "confusion_matrix_labels": RISK_LEVELS,
            "baseline_mae_days": float(
                mean_absolute_error(
                    evaluation.ready_age_days, np.full(len(evaluation), baseline_age)
                )
            ),
            "baseline_macro_f1": float(
                f1_score(
                    evaluation.risk_level,
                    [baseline_risk] * len(evaluation),
                    labels=RISK_LEVELS,
                    average="macro",
                    zero_division=0,
                )
            ),
        },
        "evaluation_age_days": evaluation_age,
        "training_age_range": [7, 42],
        "seed": seed,
        "n_estimators": regressor_params["n_estimators"],
        "model_params": {"regressor": regressor_params, "classifier": classifier_params},
        "tuning": tuning,
        "split": {
            "train_batch_ids": sorted(map(int, train_ids)),
            "test_batch_ids": sorted(map(int, test_ids)),
            "train_rows": len(train_rows),
            "test_snapshots": len(evaluation),
        },
        "data_sha256": data_hash,
        "reference_model": (
            {"version": reference["version"], "metrics": reference["metrics"]}
            if reference is not None
            else None
        ),
        "dependencies": {
            name: importlib.metadata.version(name)
            for name in ["numpy", "pandas", "scikit-learn", "lightgbm", "shap", "joblib"]
        },
        "limitations": [
            "Модель восстанавливает правило синтетического генератора, а не физику созревания.",
            "Оценка на 20 % отдельных партий в фиксированном возрасте; не валидация на заводе.",
            "Вероятности классов не калиброваны на реальных данных.",
        ],
    }
    output.mkdir(parents=True, exist_ok=False)
    joblib.dump(
        {
            "regressor": regressor,
            "classifier": classifier,
            "features": FEATURES,
            "feature_schema_version": SCHEMA_VERSION,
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
    parser.add_argument("--n-estimators", type=int, default=160)
    parser.add_argument(
        "--tune", action="store_true", help="Подобрать параметры по CV внутри train"
    )
    parser.add_argument("--cv-folds", type=int, default=3)
    parser.add_argument(
        "--reference-info", type=Path, help="Сохранить split из model_info.json прежней версии"
    )
    args = parser.parse_args()
    output = train(
        args.data,
        args.output,
        args.seed,
        args.n_estimators,
        tune=args.tune,
        cv_folds=args.cv_folds,
        reference_info=args.reference_info,
    )
    print(f"Model saved to {output}")
    print((output / "model_info.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
