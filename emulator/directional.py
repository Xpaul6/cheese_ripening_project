"""Directional stress benchmark. Its response functions are assumptions, not biology."""

import numpy as np
import pandas as pd

SCENARIOS = ("mixed", "hot", "cold", "dry", "wet", "late", "reversal", "combined")
DIRECTIONS = ("hot", "cold", "dry", "wet")


def generate_directional_batches(n_batches=200, seed=42, scenario="mixed"):
    if n_batches < 3 or scenario not in SCENARIOS:
        raise ValueError("Нужны минимум 3 партии и известный направленный сценарий")
    rng = np.random.default_rng(seed)
    rows = []
    for batch_id in range(1, n_batches + 1):
        intensity = rng.uniform(0.2, 5.5)
        shares = rng.dirichlet([0.7] * 4)
        if scenario in DIRECTIONS:
            shares = np.eye(4)[DIRECTIONS.index(scenario)] * 0.9 + 0.025
        hours = np.maximum(0, intensity * shares[None, :] * 2 + rng.normal(0, 0.12, (120, 4)))
        # Smooth weather/process variation does not reveal the future target.
        shock = np.zeros(120)
        for day in range(1, 120):
            shock[day] = 0.75 * shock[day - 1] + rng.normal(0, 0.25)
        hours *= np.exp(shock[:, None] * 0.25)
        if scenario == "late":
            onset = int(rng.integers(28, 40))
            direction = int(rng.integers(0, 4))
            hours[onset : onset + 8, direction] += rng.uniform(3, 9)
        elif scenario == "reversal":
            onset = int(rng.integers(18, 29))
            hours[onset:] = hours[onset:, [1, 0, 3, 2]]
        elif scenario == "combined":
            onset = int(rng.integers(10, 26))
            directions = [0, 3] if rng.random() < 0.5 else [1, 2]
            for direction in directions:
                hours[onset : onset + 12, direction] += rng.uniform(2, 5)
        else:
            # Development includes shorter shocks, not the held-out scenario families.
            onset = int(rng.integers(3, 25))
            hours[onset : onset + 3, int(rng.integers(0, 4))] += rng.uniform(0, 2)
        for pair in ([0, 1], [2, 3]):
            hours[:, pair] *= np.minimum(1, 24 / np.maximum(hours[:, pair].sum(axis=1), 1e-12))[
                :, None
            ]
        amplitudes = rng.uniform([0.3, 0.3, 1, 1], [3.5, 3.5, 9, 9])
        doses = hours * amplitudes
        totals = doses[:50].sum(axis=0)
        hidden = rng.normal()
        score = totals @ np.array([0.75, 0.2, 0.12, 0.3]) + 18 * hidden
        risk = "low" if score < 130 else "medium" if score < 300 else "high"
        fat, protein, acidity = rng.uniform(3, 4.5), rng.uniform(2.8, 3.7), rng.uniform(16, 20)
        mass = rng.uniform(5, 15)
        ready = float(
            np.clip(
                55
                + totals @ np.array([-0.008, 0.035, 0.003, 0.008])
                + 1.8 * (fat - 3.5)
                - 2 * (protein - 3.2)
                + 0.2 * (mass - 10)
                + hidden
                + rng.normal(0, 0.6),
                46,
                110,
            )
        )
        losses = np.cumsum(
            np.clip(
                0.10 + 0.004 * doses[:, 2] - 0.001 * doses[:, 3] + rng.normal(0, 0.025, 120),
                0.01,
                0.6,
            )
        )
        started = pd.Timestamp("2025-01-15") - pd.Timedelta(days=int(rng.integers(0, 15)))
        for day in range(1, int(np.ceil(ready)) + 1):
            h, d = hours[day - 1], doses[day - 1]
            rows.append(
                dict(
                    batch_id=batch_id,
                    started_at=started.date().isoformat(),
                    date=(started + pd.Timedelta(days=day)).date().isoformat(),
                    age_days=day,
                    period_no=1 if day < 16 else 2 if day < 46 else 3,
                    hours_out_temp=float(h[0] + h[1]),
                    hours_out_rh=float(h[2] + h[3]),
                    max_deviation=float(max(amplitudes[:2][h[:2] > 0], default=0)),
                    crit_alerts=int(rng.poisson((h[0] + h[1]) * 0.08)),
                    milk_fat=fat,
                    milk_protein=protein,
                    milk_acidity=acidity,
                    initial_mass=mass,
                    mass_loss_pct=float(losses[day - 1]),
                    ready_age_days=ready,
                    risk_level=risk,
                    **{f"hours_{name}": float(h[i]) for i, name in enumerate(DIRECTIONS)},
                    degree_hours_hot=float(d[0]),
                    degree_hours_cold=float(d[1]),
                    rh_point_hours_dry=float(d[2]),
                    rh_point_hours_wet=float(d[3]),
                )
            )
    return pd.DataFrame(rows)
