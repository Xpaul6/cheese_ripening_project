"""Evaluate saved artifacts on untouched batches; never tunes or selects a model."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from ml.evaluation import evaluate
from ml.serve.model import PredictionModel


def benchmark(model_dir, csv_path, *, independent=False):
    model = PredictionModel(Path(model_dir))
    csv_path = Path(csv_path)
    data_hash = hashlib.sha256(csv_path.read_bytes()).hexdigest()
    same_source = data_hash == model.info["data_sha256"]
    if data_hash == model.info.get("risk_training", {}).get("data_sha256"):
        raise ValueError("Нельзя использовать обучающие партии риска как independent-тест")
    if independent == same_source:
        raise ValueError(
            "Для нового независимого датасета задайте --independent; для исходного — не задавайте"
        )
    frame = model.build_features(pd.read_csv(csv_path), training=True)
    last = frame.groupby("batch_id").tail(1)
    if (last.age_days < np.ceil(last.ready_age_days)).any():
        raise ValueError("Для оценки нужны завершённые партии")
    if same_source:
        frame = frame[frame.batch_id.isin(model.info["split"]["test_batch_ids"])]
    rows = frame[frame.age_days.between(7, 42) & (frame.age_days < frame.ready_age_days)]
    radius = model.info.get("uncertainty", {}).get("radius_days")
    return {
        "model_version": model.info["version"],
        "data_sha256": data_hash,
        "scope": "independent_generator_sample" if independent else "held_out_batches",
        "batches": int(rows.batch_id.nunique()),
        **evaluate(rows, model.regressor, model.classifier, model.features, radius),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--independent", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = benchmark(args.model, args.data, independent=args.independent)
    text = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
