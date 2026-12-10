"""Reproducible, deliberately simplified synthetic batch outcomes (not biology)."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd


def generate_batches(n_batches: int = 200, seed: int = 42) -> pd.DataFrame:
    if n_batches < 3:
        raise ValueError("Нужно минимум 3 партии")
    rng = np.random.default_rng(seed)
    rows = []
    for batch_id in range(1, n_batches + 1):
        severity = (batch_id - 1) % 3
        intensity = rng.uniform(*[(0.05, 0.6), (1.3, 2.4), (3.4, 5.2)][severity])
        temp = np.clip(rng.normal(intensity, 0.5, 75), 0, 24)
        rh = np.clip(rng.normal(intensity * 1.3, 0.7, 75), 0, 24)
        deviation = np.maximum(0, temp * 0.35 + rng.normal(0.1, 0.2, 75))
        critical = rng.poisson(temp * 0.1)
        fat, protein, acidity = rng.uniform(3.0, 4.5), rng.uniform(2.8, 3.7), rng.uniform(16, 20)
        mass = rng.uniform(5, 15)
        # Outcome is defined at a nominal 50-day horizon. Future deviations are
        # used only for labels, never for features of an earlier snapshot.
        exposure = float(temp[:50].sum() + 0.6 * rh[:50].sum())
        risk = "low" if exposure < 90 else "medium" if exposure < 225 else "high"
        ready_age = float(
            54
            + 0.018 * temp[:50].sum()
            + 0.01 * rh[:50].sum()
            + 1.2 * (fat - 3.5)
            - 1.5 * (protein - 3.2)
            + 0.2 * (mass - 10)
            + 0.1 * (acidity - 18)
            + rng.normal(0, 0.6)
        )
        started = pd.Timestamp("2025-01-15") - pd.Timedelta(days=int(rng.integers(0, 15)))
        for day in range(1, int(np.ceil(ready_age)) + 1):
            rows.append(
                {
                    "batch_id": batch_id,
                    "started_at": started.date().isoformat(),
                    "date": (started + pd.Timedelta(days=day)).date().isoformat(),
                    "age_days": day,
                    "period_no": 1 if day <= 14 else 2 if day <= 35 else 3,
                    "hours_out_temp": float(temp[day - 1]),
                    "hours_out_rh": float(rh[day - 1]),
                    "max_deviation": float(deviation[day - 1]),
                    "crit_alerts": int(critical[day - 1]),
                    "milk_fat": fat,
                    "milk_protein": protein,
                    "milk_acidity": acidity,
                    "initial_mass": mass,
                    "mass_loss_pct": float(day * 0.12 + rh[:day].sum() * 0.008),
                    "ready_age_days": ready_age,
                    "risk_level": risk,
                }
            )
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batches", type=int, default=200)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", type=Path, default=Path("data/batches.csv"))
    parser.add_argument("--snapshot-output", type=Path, default=Path("data/current.csv"))
    args = parser.parse_args()
    frame = generate_batches(args.batches, args.seed)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(args.output, index=False)
    # All batches are active at this shared model time; labels are removed.
    snapshot = frame[pd.to_datetime(frame["date"]) <= pd.Timestamp("2025-02-14")]
    args.snapshot_output.parent.mkdir(parents=True, exist_ok=True)
    snapshot.drop(columns=["ready_age_days", "risk_level"]).to_csv(
        args.snapshot_output, index=False
    )
    print(f"Saved {len(frame)} daily rows / {args.batches} batches to {args.output}")
    print(f"Demo snapshot: {args.snapshot_output}; model time: 2025-02-14T00:00:00Z")


if __name__ == "__main__":
    main()
