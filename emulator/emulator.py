import asyncio
import logging
import os
from asyncio import Lock
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta
from math import ceil
from pathlib import Path
from time import monotonic
from typing import Annotated, Literal

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi import Path as ApiPath
from fastapi.responses import RedirectResponse, StreamingResponse
from pydantic import AwareDatetime, BaseModel, Field

from emulator.autonomous import TelemetryState, make_live_batch
from emulator.scenarios import Scenario, make_batch

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT.parent / ".env")

CommandType = Literal["cool", "heat", "humidify", "dehumidify"]
CameraPath = Annotated[int, ApiPath(ge=1, le=2_147_483_647)]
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
        minutes = int(os.getenv("EMULATOR_BATCH_MINUTES", "96"))
        seconds_per_hour = float(os.getenv("EMULATOR_SECONDS_PER_MODEL_HOUR", "1.2"))
        interval = minutes * seconds_per_hour / 60
        app.state.telemetry = TelemetryState(
            running=os.getenv("EMULATOR_AUTO_START", "1") == "1",
            interval=interval,
            minutes=minutes,
            next_tick=monotonic(),
        )
        task = asyncio.create_task(run_telemetry(app))
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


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
        if relay_client_errors and status in (400, 404, 409, 422):
            try:
                detail = error.response.json().get("detail")
            except (ValueError, AttributeError):
                detail = None
            if not isinstance(detail, str):
                detail = "Проверьте заполненные данные"
            raise HTTPException(status, detail) from error
        if status == 404:
            raise HTTPException(404, "Камера не найдена") from error
        raise HTTPException(502, f"Backend вернул HTTP {status} для {path}") from error
    except (httpx.RequestError, ValueError) as error:
        raise HTTPException(502, f"Не удалось получить ответ от backend для {path}") from error


class TelemetryMode(BaseModel):
    running: bool


async def first_model_minute(app: FastAPI) -> datetime:
    clock = await backend_json(app.state.backend, "GET", "/api/v1/model-clock")
    if clock["model_now"] is None:
        app.state.command_events.clear()
        return datetime.now(UTC).replace(second=0, microsecond=0)
    return datetime.fromisoformat(clock["model_now"]) + timedelta(minutes=1)


async def active_equipment(app: FastAPI, cameras: list[dict]) -> dict[int, set[str]]:
    active = {}
    local = app.state.command_events
    types = ("heat", "cool", "humidify", "dehumidify")
    for camera in cameras:
        camera_id = camera["id"]
        # Restore the last acknowledged actuator state after a process restart.
        journal = await backend_json(
            app.state.backend,
            "GET",
            f"/api/v1/cameras/{camera_id}/commands",
            params={"actuator_state": True},
        )
        enabled = {command["type"] for command in journal if not command["released_delivered"]}
        for kind in types:
            event = local.get((camera_id, kind))
            if event is not None:
                if event.enabled:
                    enabled.add(kind)
                else:
                    enabled.discard(kind)
        active[camera_id] = enabled
    return active


async def configured_cameras(app: FastAPI) -> list[dict]:
    cameras = await backend_json(app.state.backend, "GET", "/api/v1/cameras")
    regimes = await backend_json(app.state.backend, "GET", "/api/v1/settings/regimes")
    latest = {regime["camera_id"]: regime for regime in regimes}
    for camera in cameras:
        camera["regime"] = latest.get(camera["id"], camera.get("regime"))
    return [camera for camera in cameras if camera.get("regime") is not None]


async def run_telemetry(app: FastAPI) -> None:
    state = app.state.telemetry
    while True:
        await asyncio.sleep(min(0.1, state.interval))
        if not state.running or monotonic() < state.next_tick:
            continue
        async with app.state.scenario_lock:
            if not state.running or monotonic() < state.next_tick:
                continue
            state.next_tick += state.interval
            if state.next_tick <= monotonic():
                state.next_tick = monotonic() + state.interval
            try:
                first = await first_model_minute(app)
                cameras = await configured_cameras(app)
                equipment = await active_equipment(app, cameras)
                minutes = min(state.minutes, max(1, 2000 // max(1, len(cameras))))
                # Hold the warning long enough to show before advancing the long-fault scenario.
                if state.fault == Scenario.COOLING_FAILURE:
                    minutes = 1
                batch = make_live_batch(first, minutes, cameras, equipment, state.fault)
                if batch["readings"]:
                    await backend_json(app.state.backend, "POST", "/api/v1/ingest", json=batch)
            except HTTPException as error:
                logger.warning("Autonomous telemetry deferred: %s", error.detail)


@app.get("/demo/telemetry")
async def telemetry_mode(request: Request) -> TelemetryMode:
    return TelemetryMode(running=request.app.state.telemetry.running)


@app.put("/demo/telemetry")
async def set_telemetry_mode(request: Request, mode: TelemetryMode) -> TelemetryMode:
    async with request.app.state.scenario_lock:
        state = request.app.state.telemetry
        state.running = mode.running
        if mode.running:
            state.next_tick = monotonic()
    return mode


@app.get("/demo/stream")
async def proxy_stream(request: Request):
    client = request.app.state.backend
    upstream_request = client.build_request(
        "GET", "/api/v1/stream", timeout=httpx.Timeout(10, read=None)
    )
    try:
        upstream = await client.send(upstream_request, stream=True)
    except httpx.RequestError as error:
        raise HTTPException(502, "Поток backend недоступен") from error
    if upstream.status_code != 200:
        await upstream.aclose()
        raise HTTPException(502, "Поток backend недоступен")

    async def relay():
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            await upstream.aclose()

    return StreamingResponse(
        relay(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/demo/settings")
async def camera_settings(request: Request):
    client = request.app.state.backend
    cameras = await backend_json(client, "GET", "/api/v1/settings/cameras")
    regimes = await backend_json(client, "GET", "/api/v1/settings/regimes")
    return {"cameras": cameras, "regimes": regimes}


@app.post("/demo/settings/cameras", status_code=201)
async def add_camera(payload: dict, request: Request):
    async with request.app.state.scenario_lock:
        return await backend_json(
            request.app.state.backend,
            "POST",
            "/api/v1/settings/cameras",
            json=payload,
            relay_client_errors=True,
        )


@app.put("/demo/settings/{camera_id}/{action}")
async def edit_camera_settings(
    camera_id: CameraPath,
    action: Literal["regime", "active"],
    payload: dict,
    request: Request,
):
    path = (
        f"/api/v1/settings/regimes/{camera_id}"
        if action == "regime"
        else f"/api/v1/settings/cameras/{camera_id}/active"
    )
    # Serialize configuration changes with generating and sending the next batch.
    async with request.app.state.scenario_lock:
        return await backend_json(
            request.app.state.backend,
            "PUT",
            path,
            json=payload,
            relay_client_errors=True,
        )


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


@app.get("/demo/cameras/{camera_id}/batches")
async def camera_batches(camera_id: CameraPath, request: Request):
    return await backend_json(
        request.app.state.backend, "GET", f"/api/v1/cameras/{camera_id}/batches"
    )


@app.get("/demo/batches/{batch_id}")
async def get_batch(batch_id: Annotated[int, ApiPath(ge=1, le=2_147_483_647)], request: Request):
    return await backend_json(
        request.app.state.backend,
        "GET",
        f"/api/v1/batches/{batch_id}",
        relay_client_errors=True,
    )


@app.post("/demo/batches", status_code=201)
async def register_batch(payload: dict, request: Request):
    return await backend_json(
        request.app.state.backend,
        "POST",
        "/api/v1/batches",
        json=payload,
        relay_client_errors=True,
    )


@app.post("/emu/{camera_id}/command", status_code=204)
async def receive_command(camera_id: CameraPath, event: CommandEvent, request: Request):
    key = (camera_id, event.type)
    events = request.app.state.command_events
    previous = events.get(key)
    if previous is None or (event.ts, event.command_id, not event.enabled) > (
        previous.ts,
        previous.command_id,
        not previous.enabled,
    ):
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
        first_minute = await first_model_minute(request.app)
        cooling = await cooling_curve(request) if scenario == Scenario.RESTORE_COOLING else None
        cameras = await configured_cameras(request.app)
        regimes = {camera["id"]: camera["regime"] for camera in cameras}
        required = {
            Scenario.COOLING_FAILURE: 2,
            Scenario.LONG_COOLING_FAILURE: 2,
            Scenario.RESTORE_COOLING: 2,
            Scenario.HUMIDIFIER_FAILURE: 3,
            Scenario.BAD_READING: 2,
            Scenario.CONNECTION_LOSS: 1,
        }.get(scenario)
        if required is not None and required not in regimes:
            raise HTTPException(409, f"Для сценария нужна активная камера {required}")
        state = request.app.state.telemetry
        if scenario == Scenario.BAD_READING:
            equipment = await active_equipment(request.app, cameras)
            batch = make_live_batch(first_minute, 3, cameras, equipment, state.fault)
            failed_at = (first_minute + timedelta(minutes=1)).isoformat()
            for row in batch["readings"]:
                if row["camera_id"] == 2 and row["ts"] == failed_at:
                    row["temperature"] = 85
        else:
            batch = make_batch(scenario, first_minute, cooling=cooling, regimes=regimes)
        if not batch["readings"] or len(batch["readings"]) > 2000:
            raise HTTPException(409, "Число активных камер выходит за границы этого сценария")
        result = await backend_json(client, "POST", "/api/v1/ingest", json=batch)
        if scenario != Scenario.BAD_READING:
            state.fault = Scenario.NORMAL if scenario == Scenario.RESTORE_COOLING else scenario
        state.next_tick = monotonic() + state.interval
        return result


@app.get("/", include_in_schema=False)
async def dashboard():
    return RedirectResponse(os.getenv("FRONTEND_URL", "http://localhost:8003/"))
