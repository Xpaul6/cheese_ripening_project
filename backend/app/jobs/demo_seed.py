"""Register the example batch used in the acceptance walkthrough."""

import os
from datetime import UTC, datetime, timedelta

import httpx
from dotenv import load_dotenv

NUMBER = "ДЕМО-02"


def main() -> None:
    load_dotenv()
    with httpx.Client(base_url=os.getenv("BACKEND_URL", "http://127.0.0.1:8000")) as client:
        listing = client.get("/api/v1/cameras/2/batches").raise_for_status().json()
        if any(batch["number"] == NUMBER for batch in listing):
            print(f"Партия {NUMBER} уже зарегистрирована.")
            return
        clock = client.get("/api/v1/model-clock").raise_for_status().json()["model_now"]
        now = datetime.fromisoformat(clock) if clock else datetime.now(UTC)
        client.post(
            "/api/v1/batches",
            json={
                "number": NUMBER,
                "cheese_type": "Голландский",
                "camera_id": 2,
                "started_at": (now - timedelta(days=18)).isoformat(),
                "initial_mass": 14,
                "milk_fat": 3.8,
                "milk_protein": 3.2,
                "milk_acidity": 18,
            },
        ).raise_for_status()
        print(f"Партия {NUMBER} зарегистрирована в камере 2.")


if __name__ == "__main__":
    main()
