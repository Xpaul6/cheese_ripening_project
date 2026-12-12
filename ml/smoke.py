"""Small end-to-end fixture: generate, train, load, predict and start HTTP server."""

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import pandas as pd

from emulator.generator import generate_batches
from ml.advanced import train_advanced
from ml.train import train


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--advanced", action="store_true")
    parser.add_argument("--directional", action="store_true")
    args = parser.parse_args()
    if args.directional:
        args.advanced = True
    with tempfile.TemporaryDirectory(prefix="cheese-ml-") as temporary:
        directory = Path(temporary)
        count = 120 if args.directional else 90 if args.advanced else 30
        data = generate_batches(
            count, seed=17, profile="directional" if args.directional else "simple"
        )
        source = directory / "batches.csv"
        data.to_csv(source, index=False)
        model_dir = (
            train_advanced(
                source,
                directory / "model",
                seed=17,
                n_estimators=12,
                members=2,
                feature_schema=3 if args.directional else 2,
            )
            if args.advanced
            else train(source, directory / "model", seed=17, n_estimators=30)
        )
        snapshot = directory / "snapshot.csv"
        data[pd.to_datetime(data.date) <= "2025-02-14"].drop(
            columns=["ready_age_days", "risk_level"]
        ).to_csv(snapshot, index=False)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = dict(
            os.environ,
            ML_MODEL_DIR=str(model_dir),
            ML_ARTIFACT_MODE="demo",
            ML_FEATURES_CSV=str(snapshot),
            ML_OUTCOMES_CSV=str(source),
            ML_MODEL_NOW="2025-02-14T00:00:00Z",
        )
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "ml.serve.app:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            env=env,
        )
        try:
            base_url = f"http://127.0.0.1:{port}"
            deadline = time.monotonic() + 40
            while True:
                if process.poll() is not None:
                    raise RuntimeError("ML server exited before becoming ready")
                try:
                    with urllib.request.urlopen(base_url + "/health", timeout=2) as response:
                        assert response.status == 200
                    break
                except (urllib.error.URLError, TimeoutError):
                    if time.monotonic() >= deadline:
                        raise RuntimeError("ML readiness timeout") from None
                    time.sleep(0.25)
            request = urllib.request.Request(
                base_url + "/predict",
                data=json.dumps({"batch_ids": [1, 2, 3]}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(base_url + "/", timeout=5) as response:
                assert response.status == 200
                assert 'id="batch-select"' in response.read().decode("utf-8")
            with urllib.request.urlopen(base_url + "/demo/batches", timeout=5) as response:
                assert len(json.load(response)["batches"]) == count
            with urllib.request.urlopen(request, timeout=20) as response:
                predictions = json.load(response)["predictions"]
            assert len(predictions) == 3
            assert all(p["days_left"] >= 0 and len(p["top_factors"]) == 3 for p in predictions)
            request = urllib.request.Request(
                base_url + "/demo/predict",
                data=json.dumps({"batch_ids": [1]}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=20) as response:
                comparison = json.load(response)["predictions"][0]
            assert comparison["comparison_status"] == "available"
            assert comparison["actual_ready_date"]
            assert comparison["absolute_error_days"] == abs(comparison["error_days"])
            print("ML smoke: training, artifacts, HTTP readiness, demo page and prediction OK")
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


if __name__ == "__main__":
    main()
