import os
from asyncio import Lock
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from math import ceil
from pathlib import Path
from typing import Annotated, Literal

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi import Path as ApiPath
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime, BaseModel, Field

from emulator.scenarios import Scenario, make_batch

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT.parent / ".env")

CommandType = Literal["cool", "heat", "humidify", "dehumidify"]
CameraPath = Annotated[int, ApiPath(ge=1, le=3)]
Period = Literal["recent", "day", "week", "all"]


class CommandEvent(BaseModel):
    command_id: Annotated[int, Field(gt=0)]
    type: CommandType
    enabled: bool
    ts: AwareDatetime


@asynccontextmanager
async def lifespan(app: FastAPI):
    backend = os.getenv("BACKEND_URL", "http://127.0.0.1:8000")
    app.state.scenario_lock = Lock()
    app.state.command_events = {}
    async with httpx.AsyncClient(base_url=backend, timeout=10) as client:
        app.state.backend = client
        yield


app = FastAPI(title="Эмулятор камер созревания", lifespan=lifespan)


async def backend_json(
    client: httpx.AsyncClient,
    method: str,
    path: str,
    *,
    relay_client_errors: bool = False,
    **kwargs,
):
    try:
        response = await client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as error:
        status = error.response.status_code
        if relay_client_errors and status in (404, 409, 422):
            try:
                detail = error.response.json().get("detail")
            except (ValueError, AttributeError):
                detail = None
            if not isinstance(detail, str):
                detail = "Проверьте данные оповещения"
            raise HTTPException(status, detail) from error
        if status == 404:
            raise HTTPException(404, "Камера не найдена") from error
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
    alerts = await backend_json(client, "GET", "/api/v1/alerts", params={"limit": 12})
    return {"cameras": cameras, "alerts": alerts}


@app.post("/demo/alerts/{alert_id}/{action}")
async def edit_alert(
    alert_id: Annotated[int, ApiPath(ge=1, le=2_147_483_647)],
    action: Literal["ack", "comments", "close"],
    request: Request,
    payload: dict | None = None,
):
    return await backend_json(
        request.app.state.backend,
        "POST",
        f"/api/v1/alerts/{alert_id}/{action}",
        json=payload,
        relay_client_errors=True,
    )


@app.post("/emu/{camera_id}/command", status_code=204)
async def receive_command(camera_id: CameraPath, event: CommandEvent, request: Request):
    key = (camera_id, event.type)
    events = request.app.state.command_events
    previous = events.get(key)
    if previous is None or (event.ts, event.command_id) > (previous.ts, previous.command_id):
        events[key] = event


@app.get("/demo/cameras/{camera_id}")
async def camera_details(camera_id: CameraPath, request: Request, period: Period = "recent"):
    client = request.app.state.backend
    path = f"/api/v1/cameras/{camera_id}"
    clock = await backend_json(client, "GET", "/api/v1/model-clock")
    commands = await backend_json(client, "GET", f"{path}/commands")
    series = {"points": [], "regimes": []}
    step = 1
    since = until = None
    if clock["model_now"] is not None:
        until = datetime.fromisoformat(clock["model_now"])
        since = datetime.fromisoformat(clock["history_started_at"])
        windows = {
            "recent": timedelta(hours=2),
            "day": timedelta(days=1),
            "week": timedelta(days=7),
        }
        if period in windows:
            since = until - min(windows[period], until - since)
        minutes = (until - since).total_seconds() / 60
        step = min(1440, max(1, ceil(minutes / 300)))
        series = await backend_json(
            client,
            "GET",
            f"{path}/readings",
            params={"from": since.isoformat(), "to": until.isoformat(), "step": step},
        )
    return {**series, "commands": commands, "step": step, "from": since, "to": until}


async def cooling_curve(request: Request) -> Callable[[int], float]:
    client = request.app.state.backend
    commands = await backend_json(
        client, "GET", "/api/v1/cameras/2/commands", params={"active": True}
    )
    command = next((item for item in commands if item["type"] == "cool"), None)
    if command is None or not command["issued_delivered"]:
        raise HTTPException(409, "Сначала запустите перегрев и дождитесь команды охлаждения")
    # Restore the actuator from the acknowledged backend state if the emulator restarted.
    key = (2, "cool")
    events = request.app.state.command_events
    active = events.get(key)
    if active is None:
        active = CommandEvent(
            command_id=command["id"], type="cool", enabled=True, ts=command["issued_at"]
        )
        events[key] = active
    if not active.enabled or active.command_id != command["id"]:
        raise HTTPException(409, "Команда охлаждения ещё не получена эмулятором")

    cameras = await backend_json(client, "GET", "/api/v1/cameras")
    camera = next(item for item in cameras if item["id"] == 2)
    if camera["temperature"] is None or camera.get("regime") is None:
        raise HTTPException(409, "Нет пригодных показаний или режима камеры 2")
    maximum = camera["regime"]["temp_max"]
    start = camera["temperature"]

    def temperature_after(minutes: int) -> float:
        return round(max(maximum, start - 0.65 * minutes), 2)

    return temperature_after


@app.post("/demo/scenarios/{scenario}")
async def run_scenario(scenario: Scenario, request: Request):
    client = request.app.state.backend
    async with request.app.state.scenario_lock:
        clock = await backend_json(client, "GET", "/api/v1/model-clock")
        if clock["model_now"] is None:
            request.app.state.command_events.clear()
            first_minute = datetime.now(UTC).replace(second=0, microsecond=0)
        else:
            first_minute = datetime.fromisoformat(clock["model_now"]) + timedelta(minutes=1)
        cooling = await cooling_curve(request) if scenario == Scenario.RESTORE_COOLING else None
        batch = make_batch(scenario, first_minute, cooling=cooling)
        return await backend_json(client, "POST", "/api/v1/ingest", json=batch)


app.mount("/", StaticFiles(directory=ROOT / "control", html=True), name="control")
