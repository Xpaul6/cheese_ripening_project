import asyncio
import os
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from backend.app.api.alerts import router as alerts_router
from backend.app.api.batches import router as batches_router
from backend.app.api.camera_history import router as camera_history_router
from backend.app.api.settings import router as settings_router
from backend.app.api.stream import router as stream_router
from backend.app.api.telemetry import router
from backend.app.database import Session
from backend.app.jobs.predictions import watch_predictions
from backend.app.jobs.watchdog import watch_telemetry


@asynccontextmanager
async def lifespan(app: FastAPI):
    watchdog = None
    predictions = None
    if os.getenv("TELEMETRY_WATCHDOG", "1") == "1":
        watchdog = asyncio.create_task(watch_telemetry())
    if os.getenv("ML_SCHEDULER", "1") == "1":
        predictions = asyncio.create_task(watch_predictions())
    try:
        yield
    finally:
        for task in (watchdog, predictions):
            if task is None:
                continue
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(title="Управление созреванием сыра", version="0.1.0", lifespan=lifespan)
app.include_router(router)
app.include_router(camera_history_router)
app.include_router(alerts_router)
app.include_router(batches_router)
app.include_router(stream_router)
app.include_router(settings_router)
generate_openapi = app.openapi


def openapi():
    schema = generate_openapi()
    # FastAPI assumes validation returns 422 for typed bodies.
    schema["paths"]["/api/v1/ingest"]["post"]["responses"].pop("422", None)
    return schema


app.openapi = openapi


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, error: RequestValidationError):
    if request.url.path == "/api/v1/ingest" and request.method == "POST":
        location = ".".join(str(part) for part in error.errors()[0]["loc"])
        return JSONResponse(
            status_code=400, content={"detail": f"Невалидное поле запроса: {location}"}
        )
    return await request_validation_exception_handler(request, error)


@app.get("/health")
def health():
    try:
        with Session() as session:
            session.execute(text("SELECT 1 FROM model_clock WHERE id = 1")).scalar_one()
    except SQLAlchemyError:
        return {"status": "ok", "db": "degraded"}
    return {"status": "ok", "db": "ok"}
