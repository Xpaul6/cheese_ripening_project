"""Bounded parameter search using only training batches and grouped CV."""

import numpy as np
from lightgbm import LGBMClassifier, LGBMRegressor
from sklearn.metrics import f1_score, log_loss, mean_absolute_error
from sklearn.model_selection import StratifiedKFold

from ml.features import FEATURES, RISK_LEVELS

REGRESSION_CANDIDATES = [
    {},
    dict(n_estimators=300, learning_rate=0.03, num_leaves=7, min_child_samples=30, reg_lambda=1),
    dict(n_estimators=500, learning_rate=0.025, num_leaves=7, min_child_samples=40, reg_lambda=4),
    dict(n_estimators=300, learning_rate=0.04, num_leaves=15, min_child_samples=30, reg_lambda=2),
    dict(n_estimators=250, learning_rate=0.04, num_leaves=31, min_child_samples=40, reg_lambda=4),
    dict(n_estimators=400, learning_rate=0.03, num_leaves=15, min_child_samples=60, reg_lambda=8),
    dict(n_estimators=180, learning_rate=0.05, num_leaves=7, min_child_samples=80, reg_lambda=10),
    dict(n_estimators=300, learning_rate=0.03, num_leaves=5, min_child_samples=50, reg_lambda=5),
    dict(n_estimators=400, learning_rate=0.03, num_leaves=31, min_child_samples=25, reg_lambda=2),
    dict(n_estimators=250, learning_rate=0.04, num_leaves=15, min_child_samples=15, reg_lambda=10),
    dict(n_estimators=400, learning_rate=0.025, num_leaves=7, min_child_samples=25, reg_lambda=10),
    dict(n_estimators=200, learning_rate=0.05, num_leaves=7, min_child_samples=40, reg_lambda=2),
]
CLASSIFICATION_CANDIDATES = [
    {},
    dict(n_estimators=60, learning_rate=0.06, num_leaves=7, min_child_samples=30, reg_lambda=2),
    dict(n_estimators=100, learning_rate=0.04, num_leaves=7, min_child_samples=40, reg_lambda=2),
    dict(n_estimators=160, learning_rate=0.04, num_leaves=7, min_child_samples=30, reg_lambda=4),
]


def batch_weights(rows):
    weights = 1 / rows.groupby("batch_id")["batch_id"].transform("size")
    return weights / weights.mean()


def tune_parameters(
    rows,
    base_params: dict,
    evaluation_age: int = 30,
    folds: int = 3,
    seed: int = 42,
    regression_candidates=None,
    classification_candidates=None,
    feature_names=None,
):
    feature_names = FEATURES if feature_names is None else feature_names
    batches = rows.groupby("batch_id").risk_level.first()
    if folds < 2 or batches.value_counts().min() < folds:
        raise ValueError("Для CV нужны минимум два разбиения и достаточно партий каждого риска")
    splitter = StratifiedKFold(n_splits=folds, shuffle=True, random_state=seed)
    partitions, partition_info = [], []
    for training, validation in splitter.split(batches.index, batches):
        train_ids = batches.index[training]
        validation_ids = batches.index[validation]
        fold_train = rows[rows.batch_id.isin(train_ids)]
        fold_validation = rows[
            rows.batch_id.isin(validation_ids) & (rows.age_days == evaluation_age)
        ]
        if len(fold_validation) != len(validation_ids):
            raise ValueError("Для каждой CV-партии нужен снимок в возрасте оценки")
        partitions.append((fold_train, fold_validation))
        partition_info.append(
            {
                "train_batch_ids": sorted(map(int, train_ids)),
                "validation_batch_ids": sorted(map(int, validation_ids)),
            }
        )
    regression_candidates = (
        REGRESSION_CANDIDATES if regression_candidates is None else regression_candidates
    )
    classification_candidates = (
        CLASSIFICATION_CANDIDATES
        if classification_candidates is None
        else classification_candidates
    )
    if not regression_candidates or not classification_candidates:
        raise ValueError("Список кандидатов не должен быть пустым")
    regression_trials, classification_trials = [], []
    for index, overrides in enumerate(regression_candidates):
        params = {**base_params, **overrides}
        scores = []
        for training, validation in partitions:
            model = LGBMRegressor(**params)
            model.fit(
                training[feature_names],
                training.ready_age_days,
                sample_weight=batch_weights(training),
            )
            scores.append(
                float(
                    mean_absolute_error(
                        validation.ready_age_days, model.predict(validation[feature_names])
                    )
                )
            )
        trial = {
            "params": params,
            "fold_mae_days": scores,
            "mean_mae_days": float(np.mean(scores)),
            "std_mae_days": float(np.std(scores)),
        }
        regression_trials.append(trial)
        print(
            f"CV regression {index + 1}/{len(regression_candidates)}: "
            f"MAE={trial['mean_mae_days']:.4f} days",
            flush=True,
        )
    for index, overrides in enumerate(classification_candidates):
        params = {**base_params, **overrides}
        scores, losses = [], []
        for training, validation in partitions:
            model = LGBMClassifier(objective="multiclass", **params)
            model.fit(
                training[feature_names], training.risk_level, sample_weight=batch_weights(training)
            )
            scores.append(
                float(
                    f1_score(
                        validation.risk_level,
                        model.predict(validation[feature_names]),
                        labels=RISK_LEVELS,
                        average="macro",
                        zero_division=0,
                    )
                )
            )
            losses.append(
                float(
                    log_loss(
                        validation.risk_level,
                        model.predict_proba(validation[feature_names]),
                        labels=model.classes_,
                    )
                )
            )
        trial = {
            "params": params,
            "fold_macro_f1": scores,
            "fold_log_loss": losses,
            "mean_macro_f1": float(np.mean(scores)),
            "mean_log_loss": float(np.mean(losses)),
        }
        classification_trials.append(trial)
        print(
            f"CV risk {index + 1}/{len(classification_candidates)}: "
            f"macro-F1={trial['mean_macro_f1']:.4f}",
            flush=True,
        )
    best_regression = min(regression_trials, key=lambda trial: trial["mean_mae_days"])
    best_classification = min(
        classification_trials, key=lambda trial: (-trial["mean_macro_f1"], trial["mean_log_loss"])
    )
    report = {
        "strategy": "stratified_cv_by_batch",
        "selection_scope": "training_batches_only",
        "folds": partition_info,
        "evaluation_age_days": evaluation_age,
        "regression_trials": regression_trials,
        "classification_trials": classification_trials,
        "best_regression_cv_mae_days": best_regression["mean_mae_days"],
        "best_classification_cv_macro_f1": best_classification["mean_macro_f1"],
    }
    return best_regression["params"], best_classification["params"], report
