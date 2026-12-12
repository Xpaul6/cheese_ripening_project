"""Frozen multi-metric promotion gate on fresh independent synthetic batches."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import f1_score

from ml.advanced_features import build_advanced_features
from ml.evaluation import evaluate
from ml.features import RISK_LEVELS
from ml.release_rules import RULES_VERSION
from ml.serve.model import PredictionModel

CONTROL_AGES = ["7", "14", "21", "30", "42"]
RULES = {
    "min_f1_gain": 0.01,
    "min_paired_ci_lower_gain": 0.0,
    "max_high_recall_drop": 0.01,
    "max_age_f1_drop": 0.01,
    "max_log_loss_ratio": 1.03,
    "max_brier_ratio": 1.03,
    "max_readiness_mae_ratio": 1.01,
}


def paired_f1_interval(truth, candidate, reference, *, seed=2026, repeats=1000):
    truth, candidate, reference = map(np.asarray, (truth, candidate, reference))
    rng = np.random.default_rng(seed)
    differences = []
    for _ in range(repeats):
        indexes = rng.integers(0, len(truth), len(truth))
        differences.append(
            f1_score(
                truth[indexes],
                candidate[indexes],
                labels=RISK_LEVELS,
                average="macro",
                zero_division=0,
            )
            - f1_score(
                truth[indexes],
                reference[indexes],
                labels=RISK_LEVELS,
                average="macro",
                zero_division=0,
            )
        )
    return list(map(float, np.quantile(differences, [0.025, 0.975])))


def high_recall(metrics):
    matrix = np.asarray(metrics["confusion_matrix"])
    index = metrics["confusion_matrix_labels"].index("high")
    return float(matrix[index, index] / max(1, matrix[index].sum()))


def assess(candidate, reference, ci):
    c, r = candidate["by_age"]["30"], reference["by_age"]["30"]
    return {
        "macro_f1_gain": c["macro_f1"] - r["macro_f1"] >= RULES["min_f1_gain"],
        "paired_f1_ci": ci[0] > RULES["min_paired_ci_lower_gain"],
        "high_recall": high_recall(c) >= high_recall(r) - RULES["max_high_recall_drop"],
        "all_ages_high_recall": all(
            high_recall(candidate["by_age"][age])
            >= high_recall(reference["by_age"][age]) - RULES["max_high_recall_drop"]
            for age in CONTROL_AGES
        ),
        "all_ages_f1": all(
            candidate["by_age"][age]["macro_f1"]
            >= reference["by_age"][age]["macro_f1"] - RULES["max_age_f1_drop"]
            for age in CONTROL_AGES
        ),
        "log_loss": c["log_loss"] <= r["log_loss"] * RULES["max_log_loss_ratio"],
        "brier": c["brier_multiclass"] <= r["brier_multiclass"] * RULES["max_brier_ratio"],
    }


def validate_candidate(candidate_dir, parent_dir, baseline_dir, source, *, repeats=1000):
    directories = {"candidate": candidate_dir, "parent": parent_dir, "baseline": baseline_dir}
    models = {key: PredictionModel(Path(path)) for key, path in directories.items()}
    source = Path(source)
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    data = pd.read_csv(source)
    for model in models.values():
        if source_hash in {
            model.info["data_sha256"],
            model.info.get("risk_training", {}).get("data_sha256"),
        }:
            raise ValueError("Финальный набор совпадает с обучающим источником")
        seen = set(model.info["split"]["train_batch_ids"] + model.info["split"]["test_batch_ids"])
        risk = model.info.get("risk_training", {})
        seen.update(risk.get("fit_batch_ids", []) + risk.get("calibration_batch_ids", []))
        if seen & set(data.batch_id.unique()):
            raise ValueError("Для подтверждающего набора используйте отдельное пространство ID")
    frame = build_advanced_features(data, training=True)
    last = frame.groupby("batch_id").tail(1)
    if (last.age_days < np.ceil(last.ready_age_days)).any():
        raise ValueError("Финальная проверка требует завершённых партий")
    rows = frame[frame.age_days.between(7, 42) & (frame.age_days < frame.ready_age_days)]
    evaluation = rows[rows.age_days == 30]
    if len(evaluation) < 300 or len(evaluation) != rows.batch_id.nunique():
        raise ValueError("Для подтверждения нужно минимум 300 партий со снимком 30 суток")
    reports = {
        key: evaluate(
            rows,
            model.regressor,
            model.classifier,
            model.features,
            model.info.get("uncertainty", {}).get("radius_days"),
        )
        for key, model in models.items()
    }
    predictions = {
        key: model.classifier.predict(evaluation[model.features]) for key, model in models.items()
    }
    checks, intervals = {}, {}
    for key in ["parent", "baseline"]:
        interval = paired_f1_interval(
            evaluation.risk_level, predictions["candidate"], predictions[key], repeats=repeats
        )
        intervals[key] = interval
        checks[key] = assess(reports["candidate"], reports[key], interval)
    checks["readiness"] = {
        "mae_unchanged": reports["candidate"]["mae_all_ages_batch_mean"]
        <= reports["parent"]["mae_all_ages_batch_mean"] * RULES["max_readiness_mae_ratio"]
    }
    passed = all(all(group.values()) for group in checks.values())
    return {
        "status": "passed" if passed else "rejected",
        "rules": RULES,
        "rules_version": RULES_VERSION,
        "scope": "fresh_confirmation_synthetic_varied",
        "data_sha256": source_hash,
        "batches": int(rows.batch_id.nunique()),
        "paired_bootstrap_repeats": repeats,
        "paired_bootstrap_seed": 2026,
        "paired_f1_difference_95ci": intervals,
        "model_versions": {key: model.info["version"] for key, model in models.items()},
        "checks": checks,
        "evaluation": reports,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--parent", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    report = validate_candidate(args.candidate, args.parent, args.baseline, args.data)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    if args.record:
        path = args.candidate / "model_info.json"
        info = json.loads(path.read_text(encoding="utf-8"))
        info["promotion"] = report
        info["evaluation"] = report["evaluation"]["candidate"]
        info["metrics"] = {
            **info["evaluation"]["by_age"]["30"],
            "mae_all_ages_batch_mean": info["evaluation"]["mae_all_ages_batch_mean"],
        }
        path.write_text(
            json.dumps(info, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
    print(
        json.dumps(
            {
                "status": report["status"],
                "checks": report["checks"],
                "paired_f1_difference_95ci": report["paired_f1_difference_95ci"],
            },
            indent=2,
        )
    )
    if report["status"] != "passed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
