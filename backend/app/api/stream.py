import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from backend.app.api.alerts import list_alerts
from backend.app.api.telemetry import list_cameras

router = APIRouter(prefix="/api/v1")


def snapshot() -> dict:
    return {
        "cameras": [camera.model_dump(mode="json") for camera in list_cameras()],
        "alerts": [alert.model_dump(mode="json") for alert in list_alerts(limit=12)],
    }


def event(name: str, payload: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


async def events(request: Request) -> AsyncIterator[str]:
    previous = await asyncio.to_thread(snapshot)
    yield "retry: 3000\n" + event("snapshot", previous)
    idle = 0
    while not await request.is_disconnected():
        await asyncio.sleep(0.5)
        current = await asyncio.to_thread(snapshot)
        old_cameras = {camera["id"]: camera for camera in previous["cameras"]}
        new_cameras = {camera["id"]: camera for camera in current["cameras"]}
        changed_configuration = any(
            old_cameras.get(camera_id, {}).get(field) != camera.get(field)
            for camera_id, camera in new_cameras.items()
            for field in ("regime", "batches_count")
        )
        if old_cameras.keys() != new_cameras.keys() or changed_configuration:
            yield event("snapshot", current)
        for camera_id, camera in new_cameras.items():
            old = old_cameras.get(camera_id)
            if (
                old is not None
                and camera["last_reading_at"] != old["last_reading_at"]
                and camera["temperature"] is not None
            ):
                yield event(
                    "reading",
                    {
                        "camera_id": camera_id,
                        "ts": camera["last_reading_at"],
                        "temperature": camera["temperature"],
                        "humidity": camera["humidity"],
                    },
                )
            if old is None or camera["status"] != old["status"]:
                yield event("camera_status", {"camera_id": camera_id, "status": camera["status"]})
        old_alerts = {alert["id"]: alert for alert in previous["alerts"]}
        for alert in current["alerts"]:
            if alert != old_alerts.get(alert["id"]):
                yield event("alert", {**alert, "alert_id": alert["id"]})
        if current == previous:
            idle += 1
            if idle >= 20:
                yield ": keep-alive\n\n"
                idle = 0
        else:
            idle = 0
        previous = current


@router.get(
    "/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}},
)
async def stream_events(request: Request) -> StreamingResponse:
    return StreamingResponse(
        events(request),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
