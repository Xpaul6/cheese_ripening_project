"""Refine only the risk head on independent batches; keep readiness unchanged."""

import argparse
import copy
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from lightgbm import LGBMClassifier
from sklearn.metrics import f1_score, log_loss, recall_score
from sklearn.model_selection import StratifiedKFold, train_test_split

from ml.advanced_features import ADVANCED_FEATURES, build_advanced_features
from ml.ensemble import RiskEnsemble
from ml.features import RISK_LEVELS
from ml.train import git_revision
from ml.tuning import batch_weights

AGES = [7, 14, 21, 30, 42]
CANDIDATES = [
    dict(n_estimators=120, num_leaves=7, reg_lambda=2, class_weight=None),
    dict(n_estimators=250, num_leaves=15, reg_lambda=5, class_weight=None),
    dict(n_estimators=450, num_leaves=7, reg_lambda=5, class_weight=None),
    dict(n_estimators=250, num_leaves=31, reg_lambda=10, class_weight=None),
    dict(n_estimators=250, num_leaves=15, reg_lambda=5, class_weight="balanced"),
    dict(n_estimators=450, num_leaves=7, reg_lambda=5, class_weight="balanced"),
]


def select_parameters(rows, base_params, *, seed=42, candidates=None, high_recall_floor=None):
    if high_recall_floor is not None and not 0 < high_recall_floor <= 1:
        raise ValueError("high_recall_floor должен быть в диапазоне (0, 1]")
    batches = rows.groupby("batch_id").risk_level.first()
    folds = list(StratifiedKFold(3, shuffle=True, random_state=seed).split(batches.index, batches))
    trials = []
    choices = CANDIDATES if candidates is None else candidates
    if high_recall_floor is not None and candidates is None:
        choices = [
            dict(
                n_estimators=trees,
                num_leaves=leaves,
                reg_lambda=5,
                class_weight={"low": 1.0, "medium": 1.0, "high": weight},
            )
            for trees, leaves in [(120, 7), (250, 15)]
            for weight in [1.1, 1.25, 1.5]
        ]
    for candidate in choices:
        params = {**base_params, **candidate}
        fold_scores, fold_losses, fold_high_recalls = [], [], []
        for fit, valid in folds:
            training = rows[rows.batch_id.isin(batches.index[fit])]
            validation = rows[rows.batch_id.isin(batches.index[valid])]
            model = LGBMClassifier(objective="multiclass", **params)
            model.fit(
                training[ADVANCED_FEATURES],
                training.risk_level,
                sample_weight=batch_weights(training),
            )
            predictions = model.predict(validation[ADVANCED_FEATURES])
            late = validation.age_days.to_numpy() == 42
            fold_high_recalls.append(
                float(
                    recall_score(
                        validation.loc[late, "risk_level"],
                        predictions[late],
                        labels=["high"],
                        average="macro",
                        zero_division=0,
                    )
                )
            )
            age_scores = [
                f1_score(
                    validation.loc[validation.age_days == age, "risk_level"],
                    predictions[validation.age_days.to_numpy() == age],
                    labels=RISK_LEVELS,
                    average="macro",
                    zero_division=0,
                )
                for age in AGES
            ]
            fold_scores.append(float(np.mean(age_scores)))
            fold_losses.append(
                float(
                    log_loss(
                        validation.risk_level,
                        model.predict_proba(validation[ADVANCED_FEATURES]),
                        labels=model.classes_,
                    )
                )
            )
        trials.append(
            {
                "params": params,
                "fold_macro_f1_mean_ages": fold_scores,
                "mean_macro_f1": float(np.mean(fold_scores)),
                "mean_log_loss": float(np.mean(fold_losses)),
                "fold_high_recall_age42": fold_high_recalls,
                "mean_high_recall_age42": float(np.mean(fold_high_recalls)),
            }
        )
        print(f"Risk CV {len(trials)}: F1={trials[-1]['mean_macro_f1']:.4f}", flush=True)
    if not trials:
        raise ValueError("Нет кандидатов для классификатора")
    eligible = [
        t
        for t in trials
        if high_recall_floor is None or t["mean_high_recall_age42"] >= high_recall_floor
    ]
    if not eligible:
        raise ValueError("Ни один кандидат не достиг порога high recall на CV")
    best = min(eligible, key=lambda t: (-t["mean_macro_f1"], t["mean_log_loss"]))
    return best["params"], {
        "strategy": "stratified_group_cv_multi_age",
        "selection_scope": "risk_fit_batches_only",
        "ages": AGES,
        "fold_validation_batch_ids": [sorted(map(int, batches.index[v])) for _, v in folds],
        "trials": trials,
        "high_recall_age42_floor": high_recall_floor,
    }


def refine_risk(
    parent_dir,
    csv_path,
    output,
    *,
    seed=42,
    members=5,
    tune=True,
    n_estimators=250,
    high_recall_floor=None,
):
    parent_dir, csv_path, output = map(Path, (parent_dir, csv_path, output))
    if output.exists():
        raise FileExistsError(f"Каталог модели уже существует: {output}")
    if not 2 <= members <= 10:
        raise ValueError("Нужно от 2 до 10 участников ансамбля")
    parent_info = json.loads((parent_dir / "model_info.json").read_text(encoding="utf-8"))
    if parent_info["feature_schema_version"] != 2 or parent_info["features"] != ADVANCED_FEATURES:
        raise ValueError("Нужна родительская модель со схемой v2")
    source_hash = hashlib.sha256(csv_path.read_bytes()).hexdigest()
    used_hashes = {
        parent_info["data_sha256"],
        parent_info.get("risk_training", {}).get("data_sha256"),
    }
    if source_hash in used_hashes:
        raise ValueError("Для дообучения риска нужен новый независимый набор партий")
    frame = build_advanced_features(pd.read_csv(csv_path), training=True)
    last = frame.groupby("batch_id").tail(1)
    if (last.age_days < np.ceil(last.ready_age_days)).any():
        raise ValueError("Нужны завершённые партии")
    rows = frame[frame.age_days.isin(AGES) & (frame.age_days < frame.ready_age_days)]
    batches = rows.groupby("batch_id").risk_level.first()
    if len(batches) < 90 or batches.value_counts().min() < 15 or set(batches) != set(RISK_LEVELS):
        raise ValueError("Нужно минимум 90 партий и 15 каждого риска")
    if not rows.groupby("batch_id").age_days.nunique().eq(len(AGES)).all():
        raise ValueError("Для каждой партии нужны все пять возрастных снимков")
    fit_ids, calibration_ids = train_test_split(
        batches.index.to_numpy(), test_size=0.2, random_state=seed, stratify=batches
    )
    fit = rows[rows.batch_id.isin(fit_ids)]
    calibration = rows[rows.batch_id.isin(calibration_ids)]
    params = dict(
        n_estimators=n_estimators,
        learning_rate=0.04,
        num_leaves=15,
        min_child_samples=40,
        reg_lambda=5,
        feature_fraction=1.0,
        bagging_fraction=0.95,
        bagging_freq=1,
        n_jobs=1,
        verbosity=-1,
        deterministic=True,
        force_col_wise=True,
        random_state=seed,
    )
    selection = None
    if tune:
        params, selection = select_parameters(
            fit, params, seed=seed, high_recall_floor=high_recall_floor
        )
    models = []
    for i in range(members):
        model = LGBMClassifier(objective="multiclass", **{**params, "random_state": seed + 101 * i})
        model.fit(fit[ADVANCED_FEATURES], fit.risk_level, sample_weight=batch_weights(fit))
        models.append(model)
        print(f"Risk ensemble member {i + 1}/{members} trained", flush=True)
    classifier = RiskEnsemble(models)
    calibration_report = classifier.calibrate(
        calibration[ADVANCED_FEATURES], calibration.risk_level, batch_weights(calibration)
    )
    bundle = joblib.load(parent_dir / "models.joblib")
    bundle["classifier"] = classifier
    info = copy.deepcopy(parent_info)
    timestamp = datetime.now(UTC)
    info.update(
        {
            "version": timestamp.strftime("%Y%m%dT%H%M%S%fZ") + "-" + git_revision(),
            "trained_at": timestamp.isoformat(),
            "pipeline": "risk_refined_ensemble",
            "parent_version": parent_info["version"],
            "parent_metrics": parent_info["metrics"],
            "metrics": {},
            "evaluation": {},
            "calibration": calibration_report,
            "promotion": {"status": "not_evaluated"},
            "risk_training": {
                "data_sha256": source_hash,
                "seed": seed,
                "members": members,
                "ages": AGES,
                "params": params,
                "fit_batch_ids": sorted(map(int, fit_ids)),
                "calibration_batch_ids": sorted(map(int, calibration_ids)),
                "selection": selection,
                "readiness_head": "unchanged_parent_artifact",
            },
        }
    )
    for key in ["quality_comparison", "single_member_ablation", "tuning"]:
        info.pop(key, None)
    info["model_params"]["classifier"] = params
    info["risk_ensemble_settings"] = {"seed_step": 101, "members": members}
    output.mkdir(parents=True, exist_ok=False)
    joblib.dump(bundle, output / "models.joblib")
    (output / "model_info.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parent", type=Path, required=True)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--members", type=int, default=5)
    parser.add_argument("--high-recall-floor", type=float)
    args = parser.parse_args()
    print(
        refine_risk(
            args.parent,
            args.data,
            args.output,
            seed=args.seed,
            members=args.members,
            high_recall_floor=args.high_recall_floor,
        )
    )


if __name__ == "__main__":
    main()
