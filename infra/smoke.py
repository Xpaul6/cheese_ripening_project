"""Build and exercise an isolated Compose project, then remove its test volumes."""

import argparse
import json
import os
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


def request(base, path, payload=None, method=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        base + path, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=30) as response:
        return json.load(response)


def free_ports(count):
    # Hold all sockets together so the OS cannot return the same port twice.
    sockets = [socket.socket() for _ in range(count)]
    try:
        for sock in sockets:
            sock.bind(("127.0.0.1", 0))
        return [sock.getsockname()[1] for sock in sockets]
    finally:
        for sock in sockets:
            sock.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--small-model", action="store_true", help="CI: train a 30-batch fixture before startup"
    )
    parser.add_argument(
        "--approved-package",
        type=Path,
        help="Install and exercise an actual approved package in the isolated volume",
    )
    args = parser.parse_args()
    expected_manifest = None
    if args.small_model and args.approved_package:
        parser.error("--small-model and --approved-package are mutually exclusive")
    if args.approved_package:
        from ml.artifact_manifest import verify_manifest

        expected_manifest = verify_manifest(args.approved_package)
        args.approved_package = args.approved_package.resolve()
    project = "cheese-smoke-" + uuid.uuid4().hex[:8]
    names = ["POSTGRES_PORT", "BACKEND_PORT", "ML_PORT", "EMULATOR_PORT", "FRONTEND_PORT"]
    ports = dict(zip(names, free_ports(len(names)), strict=True))
    base = f"http://127.0.0.1:{ports['FRONTEND_PORT']}"
    emulator = f"http://127.0.0.1:{ports['EMULATOR_PORT']}"
    ml = f"http://127.0.0.1:{ports['ML_PORT']}"
    # Use the example, never the developer's credentials, .env, project or volumes.
    env = {k: v for k, v in os.environ.items() if not k.startswith("COMPOSE_")}
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#") and "=" in line:
            env.pop(line.split("=", 1)[0], None)
    env.pop("FRONTEND_URL", None)
    env.update({k: str(v) for k, v in ports.items()})
    env["FRONTEND_URL"] = base + "/"
    with tempfile.TemporaryDirectory(prefix="cheese-compose-") as temporary:
        env_file = Path(temporary) / ".env"
        env_file.write_text((ROOT / ".env.example").read_text(encoding="utf-8"), encoding="utf-8")
        compose = [
            "docker",
            "compose",
            "--env-file",
            str(env_file),
            "--project-name",
            project,
            "-f",
            str(ROOT / "infra/docker-compose.yml"),
        ]

        def run(*command):
            print("+", " ".join(command), flush=True)
            subprocess.run([*compose, *command], cwd=ROOT, env=env, check=True)

        try:
            run("config", "--quiet")
            run("build")
            if args.approved_package:
                # Empty approved volume must fail rather than silently train a baseline.
                failed = subprocess.run(
                    [*compose, "run", "--rm", "--no-deps", "-e", "ML_ARTIFACT_MODE=approved", "ml"],
                    cwd=ROOT,
                    env=env,
                )
                assert failed.returncode != 0, "Empty approved package unexpectedly started"
                run(
                    "run",
                    "--rm",
                    "--no-deps",
                    "--volume",
                    f"{args.approved_package}:/package:ro",
                    "--entrypoint",
                    "python",
                    "ml",
                    "-c",
                    "from pathlib import Path; import shutil; "
                    "from ml.artifact_manifest import verify_manifest; "
                    "verify_manifest('/package'); "
                    "target=Path('/app/ml/artifacts/runtime'); target.mkdir(parents=True,exist_ok=True); "
                    "[shutil.copy2(Path('/package')/name,target/name) for name in "
                    "['models.joblib','model_info.json','manifest.json']]; verify_manifest(target)",
                )
                env["ML_ARTIFACT_MODE"] = "approved"
            if args.small_model:
                # The production entrypoint reuses the saved fixture; no full training in CI.
                run(
                    "run",
                    "--rm",
                    "--no-deps",
                    "--entrypoint",
                    "python",
                    "ml",
                    "-c",
                    "from pathlib import Path; from emulator.generator import generate_batches; "
                    "from ml.train import train; p=Path('/tmp/smoke-batches.csv'); "
                    "generate_batches(30, seed=17).to_csv(p, index=False); "
                    "train(p, Path('/app/ml/artifacts/runtime'), seed=17, n_estimators=30)",
                )
            run("up", "-d", "--wait", "--wait-timeout", "600")
            with urllib.request.urlopen(base + "/", timeout=10) as response:
                assert 'id="mass-form"' in response.read().decode(), "Dashboard not served"
            for path in ["/app.js", "/chart.js", "/style.css", "/health"]:
                with urllib.request.urlopen(base + path, timeout=10) as response:
                    assert response.status == 200
            try:
                urllib.request.build_opener(NoRedirect).open(emulator + "/", timeout=10)
            except urllib.error.HTTPError as error:
                assert error.code == 307 and error.headers["Location"] == base + "/"
            else:
                raise AssertionError("Emulator must redirect to the published frontend URL")

            request(base, "/demo/telemetry", {"running": False}, "PUT")
            request(base, "/demo/scenarios/normal", {}, "POST")
            assert len(request(base, "/api/v1/cameras")) == 3
            with urllib.request.urlopen(base + "/api/v1/stream", timeout=15) as stream:
                assert "text/event-stream" in stream.headers["Content-Type"]
                assert any(stream.readline().startswith(b"event: snapshot") for _ in range(4))
            run("exec", "-T", "backend", "python", "-m", "backend.app.jobs.demo_seed")
            run("exec", "-T", "backend", "python", "-m", "backend.app.jobs.ml_demo_seed")
            batches = request(base, "/api/v1/cameras/2/batches")
            batch_id = next(b["id"] for b in batches if b["number"] == "ДЕМО-ML-01")
            deadline = time.monotonic() + 60
            while True:
                details = request(base, f"/api/v1/batches/{batch_id}")
                if details["prediction"]:
                    break
                if time.monotonic() >= deadline:
                    raise AssertionError(f"ML forecast not ready: {details['prediction_message']}")
                time.sleep(1)
            assert details["prediction"]["model_version"] != "unknown"
            if expected_manifest:
                assert details["prediction"]["model_version"] == expected_manifest["model_version"]
                assert request(ml, "/model/info")["version"] == expected_manifest["model_version"]
                assert details["prediction"]["validity"] == "in_domain"
                assert details["prediction"]["ready_date_interval"] is not None
            assert len(details["prediction"]["top_factors"]) == 3
            assert request(ml, "/health")["status"] == "ok"
            request(base, f"/api/v1/batches/{batch_id}/mass-checks", {"mass": 13.5})

            request(base, "/demo/scenarios/long_cooling_failure", {}, "POST")
            alerts = request(base, "/api/v1/alerts?camera_id=2&status=new")
            alert_id = next(a["id"] for a in alerts if a["parameter"] == "temperature")
            request(base, f"/api/v1/alerts/{alert_id}/ack", {}, "POST")
            comment = "Compose smoke: проверка сохранения после пересоздания контейнеров"
            request(base, f"/api/v1/alerts/{alert_id}/comments", {"text": comment})
            request(base, f"/api/v1/alerts/{alert_id}/close", {}, "POST")
            mass_loss = request(base, f"/api/v1/batches/{batch_id}")["mass_loss_pct"]
            assert mass_loss is not None
            # Reading accumulated data must not depend on a running emulator process.
            run("stop", "emulator")
            assert request(base, f"/api/v1/batches/{batch_id}")["number"] == "ДЕМО-ML-01"
            run("down")
            run("up", "-d", "--wait", "--wait-timeout", "120")
            details = request(base, f"/api/v1/batches/{batch_id}")
            assert details["number"] == "ДЕМО-ML-01" and details["mass_loss_pct"] == mass_loss
            assert details["prediction"], "Stored prediction lost on restart"
            if expected_manifest:
                assert details["prediction"]["model_version"] == expected_manifest["model_version"]
                assert request(ml, "/model/info")["version"] == expected_manifest["model_version"]
            alert = next(a for a in request(base, "/api/v1/alerts") if a["id"] == alert_id)
            assert alert["status"] == "closed"
            assert any(c["text"] == comment for c in alert["comments"])
            with urllib.request.urlopen(base + "/api/v1/stream", timeout=15) as stream:
                assert any(stream.readline().startswith(b"event: snapshot") for _ in range(4))
            print(
                "Docker smoke OK: five services, UI/assets, redirect, REST/SSE, demo, "
                "SQL ML prediction, mass, alerts/comments and persistence.",
                flush=True,
            )
        except BaseException:
            subprocess.run([*compose, "ps", "--all"], cwd=ROOT, env=env, check=False)
            subprocess.run(
                [*compose, "logs", "--no-color", "--tail=100"], cwd=ROOT, env=env, check=False
            )
            raise
        finally:
            run("down", "--volumes", "--remove-orphans")


if __name__ == "__main__":
    main()
