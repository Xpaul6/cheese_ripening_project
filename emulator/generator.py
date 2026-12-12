"""Reproducible, deliberately simplified synthetic batch outcomes (not biology)."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from emulator.directional import SCENARIOS, generate_directional_batches


def generate_batches(
    n_batches: int = 200, seed: int = 42, profile: str = "simple", *, scenario: str = "mixed"
) -> pd.DataFrame:
    if n_batches < 3:
        raise ValueError("Нужно минимум 3 партии")
    if profile == "directional":
        return generate_directional_batches(n_batches, seed, scenario)
    if scenario != "mixed":
        raise ValueError("Сценарии доступны только для directional")
    if profile == "varied":
        return generate_varied_batches(n_batches, seed)
    if profile != "simple":
        raise ValueError("Неизвестный профиль генератора")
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


def generate_varied_batches(n_batches: int, seed: int) -> pd.DataFrame:
    """Overlapping risks, correlated daily shocks and unpredictable future incidents.

    This is a harder synthetic benchmark, not a validated ripening simulation.
    Hidden batch effects and late incidents deliberately leave irreducible error.
    """
    rng = np.random.default_rng(seed)
    rows = []
    for batch_id in range(1, n_batches + 1):
        intensity = rng.uniform(0.1, 4.5)
        slope = rng.uniform(-0.02, 0.02)
        shocks = np.zeros(120)
        for day in range(1, 120):
            shocks[day] = 0.7 * shocks[day - 1] + rng.normal(0, 0.45)
        incidents = np.zeros(120)
        for _ in range(int(rng.integers(0, 4))):
            start = int(rng.integers(1, 65))
            incidents[start : start + int(rng.integers(1, 6))] += rng.uniform(1, 5)
        temp = np.clip(intensity + slope * np.arange(120) + shocks + incidents, 0, 24)
        rh = np.clip(
            0.8 * intensity + 0.5 * shocks + rng.normal(0, 0.6, 120) + 0.5 * incidents, 0, 24
        )
        deviation = np.maximum(0, 0.3 * temp + rng.normal(0.15, 0.25, 120))
        critical = rng.poisson(temp * 0.08)
        fat, protein, acidity = rng.uniform(3.0, 4.5), rng.uniform(2.8, 3.7), rng.uniform(16, 20)
        mass = rng.uniform(5, 15)
        hidden_quality = rng.normal(0, 1)
        exposure = (
            0.7 * temp[:50].sum()
            + 0.35 * rh[:50].sum()
            + 0.8 * deviation[:50].sum()
            + 15 * hidden_quality
        )
        risk = "low" if exposure < 75 else "medium" if exposure < 165 else "high"
        ready_age = float(
            np.clip(
                53
                + 0.018 * temp[:50].sum()
                + 0.012 * rh[:50].sum()
                + 1.8 * (fat - 3.5)
                - 2 * (protein - 3.2)
                + 0.2 * (mass - 10)
                + 0.3 * (acidity - 18)
                + 0.008 * np.square(temp[:50]).sum()
                + 0.015 * (temp[:50] * rh[:50]).sum()
                + 1.1 * hidden_quality
                + rng.normal(0, 0.5),
                46,
                100,
            )
        )
        # Measurements contain unrelated drying variation; no target is encoded in them.
        drying = np.clip(0.10 + rh * 0.008 + rng.normal(0, 0.02, 120), 0.01, 0.5)
        losses = np.cumsum(drying)
        started = pd.Timestamp("2025-01-15") - pd.Timedelta(days=int(rng.integers(0, 15)))
        for day in range(1, int(np.ceil(ready_age)) + 1):
            rows.append(
                dict(
                    batch_id=batch_id,
                    started_at=started.date().isoformat(),
                    date=(started + pd.Timedelta(days=day)).date().isoformat(),
                    age_days=day,
                    period_no=1 if day < 16 else 2 if day < 46 else 3,
                    hours_out_temp=float(temp[day - 1]),
                    hours_out_rh=float(rh[day - 1]),
                    max_deviation=float(deviation[day - 1]),
                    crit_alerts=int(critical[day - 1]),
                    milk_fat=fat,
                    milk_protein=protein,
                    milk_acidity=acidity,
                    initial_mass=mass,
                    mass_loss_pct=float(losses[day - 1]),
                    ready_age_days=ready_age,
                    risk_level=risk,
                )
            )
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batches", type=int, default=200)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--id-offset", type=int, default=0, help="Separate ID namespace for independent cohorts"
    )
    parser.add_argument("--profile", choices=["simple", "varied", "directional"], default="simple")
    parser.add_argument("--scenario", choices=SCENARIOS, default="mixed")
    parser.add_argument("--output", type=Path, default=Path("data/batches.csv"))
    parser.add_argument("--snapshot-output", type=Path, default=Path("data/current.csv"))
    args = parser.parse_args()
    if args.id_offset < 0:
        parser.error("--id-offset must be non-negative")
    frame = generate_batches(args.batches, args.seed, args.profile, scenario=args.scenario)
    frame["batch_id"] += args.id_offset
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
