"""Reproducible v2/v3 ablation on identical data and untouched scenario cohorts."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from sklearn.metrics import f1_score

from emulator.directional import SCENARIOS
from emulator.generator import generate_batches
from ml.advanced import train_advanced
from ml.evaluation import evaluate
from ml.features import RISK_LEVELS
from ml.serve.model import PredictionModel


def paired_gain(truth, old, new, seed=271828, repeats=500):
    rng = np.random.default_rng(seed)

    def score(y, p):
        return f1_score(y, p, labels=RISK_LEVELS, average="macro", zero_division=0)

    gains = []
    for _ in range(repeats):
        index = rng.integers(0, len(truth), len(truth))
        gains.append(score(truth[index], new[index]) - score(truth[index], old[index]))
    return {
        "macro_f1_gain": float(score(truth, new) - score(truth, old)),
        "paired_bootstrap_95pct": np.quantile(gains, [0.025, 0.975]).tolist(),
        "repeats": repeats,
    }


def run_experiment(output, *, batches=1200, scenario_batches=300, members=5, trees=300):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    training = generate_batches(batches, 424242, profile="directional")
    source = output / "training.csv"
    training.to_csv(source, index=False)
    paths = {}
    for schema in (2, 3):
        paths[schema] = train_advanced(
            source,
            output / f"v{schema}",
            seed=42,
            members=members,
            n_estimators=trees,
            feature_schema=schema,
            reference_info=paths[2] / "model_info.json" if schema == 3 else None,
        )
    return evaluate_scenarios(
        output,
        training,
        paths,
        batches=batches,
        scenario_batches=scenario_batches,
        members=members,
        trees=trees,
    )


def evaluate_scenarios(output, training, paths, *, batches, scenario_batches, members, trees):
    source = output / "training.csv"
    models = {schema: PredictionModel(path) for schema, path in paths.items()}
    assert models[2].info["split"] == models[3].info["split"]
    report = {
        "purpose": "Directional feature ablation; not a production promotion decision",
        "configuration": dict(
            training_seed=424242,
            model_seed=42,
            batches=batches,
            scenario_batches=scenario_batches,
            members=members,
            trees=trees,
        ),
        "training_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "models": {str(schema): model.info["version"] for schema, model in models.items()},
        "scope": "Synthetic assumptions only; same training data, partitions and hyperparameters",
        "scenarios": {},
    }
    for index, scenario in enumerate(SCENARIOS):
        data = generate_batches(
            scenario_batches, 910000 + index, profile="directional", scenario=scenario
        )
        data.batch_id += 100000 + index * scenario_batches
        assert not set(data.batch_id) & set(training.batch_id)
        path = output / f"{scenario}.csv"
        data.to_csv(path, index=False)
        result = {
            "seed": 910000 + index,
            "id_min": int(data.batch_id.min()),
            "id_max": int(data.batch_id.max()),
            "data_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "risk_distribution": data.groupby("batch_id")
            .risk_level.first()
            .value_counts()
            .to_dict(),
        }
        predictions = {}
        for schema, model in models.items():
            features = model.build_features(data, training=True)
            eligible = features[features.age_days.between(7, 42)]
            result[f"v{schema}"] = evaluate(
                eligible,
                model.regressor,
                model.classifier,
                model.features,
                model.info["uncertainty"]["radius_days"],
            )
            rows = eligible[eligible.age_days == 30]
            probabilities = model.classifier.predict_proba(rows[model.features])
            predictions[schema] = model.classifier.classes_[probabilities.argmax(axis=1)]
        result["paired_age_30"] = paired_gain(
            rows.risk_level.to_numpy(), predictions[2], predictions[3]
        )
        report["scenarios"][scenario] = result
        print(f"Scenario {scenario}: {result['paired_age_30']}", flush=True)
    (output / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--batches", type=int, default=1200)
    parser.add_argument("--scenario-batches", type=int, default=300)
    parser.add_argument("--members", type=int, default=5)
    parser.add_argument("--trees", type=int, default=300)
    args = parser.parse_args()
    run_experiment(
        args.output,
        batches=args.batches,
        scenario_batches=args.scenario_batches,
        members=args.members,
        trees=args.trees,
    )


if __name__ == "__main__":
    main()
