import os
from asyncio import Lock
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles

from emulator.scenarios import Scenario, make_batch

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT.parent / ".env")


@asynccontextmanager
async def lifespan(app: FastAPI):
    backend = os.getenv("BACKEND_URL", "http://127.0.0.1:8000")
    app.state.scenario_lock = Lock()
    async with httpx.AsyncClient(base_url=backend, timeout=10) as client:
        app.state.backend = client
        yield


app = FastAPI(title="Эмулятор камер созревания", lifespan=lifespan)


async def backend_json(client: httpx.AsyncClient, method: str, path: str, **kwargs):
    try:
        response = await client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as error:
        status = error.response.status_code
        raise HTTPException(502, f"Backend вернул HTTP {status} для {path}") from error
    except (httpx.RequestError, ValueError) as error:
        raise HTTPException(502, f"Не удалось получить ответ от backend для {path}") from error


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/demo/snapshot")
async def snapshot(request: Request):
    client = request.app.state.backend
    cameras = await backend_json(client, "GET", "/api/v1/cameras")
    alerts = await backend_json(client, "GET", "/api/v1/alerts")
    return {"cameras": cameras, "alerts": alerts[:12]}


@app.post("/demo/scenarios/{scenario}")
async def run_scenario(scenario: Scenario, request: Request):
    client = request.app.state.backend
    async with request.app.state.scenario_lock:
        clock = await backend_json(client, "GET", "/api/v1/model-clock")
        if clock["model_now"] is None:
            first_minute = datetime.now(UTC).replace(second=0, microsecond=0)
        else:
            first_minute = datetime.fromisoformat(clock["model_now"]) + timedelta(minutes=1)
        batch = make_batch(scenario, first_minute)
        return await backend_json(client, "POST", "/api/v1/ingest", json=batch)


app.mount("/", StaticFiles(directory=ROOT / "control", html=True), name="control")
