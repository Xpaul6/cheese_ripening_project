"""Static dashboard and same-origin gateway to the existing service APIs."""

import os
import re
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT.parent / ".env")


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with (
        httpx.AsyncClient(
            base_url=os.getenv("BACKEND_URL", "http://127.0.0.1:8000"), timeout=15
        ) as backend,
        httpx.AsyncClient(
            base_url=os.getenv("EMULATOR_URL", "http://127.0.0.1:8002"), timeout=15
        ) as emulator,
    ):
        app.state.backend = backend
        app.state.emulator = emulator
        yield


app = FastAPI(title="Созревание · интерфейс", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"status": "ok"}


async def forward(request: Request, client: httpx.AsyncClient, path: str):
    try:
        headers = {}
        if content_type := request.headers.get("content-type"):
            headers["content-type"] = content_type
        if path == "/api/v1/stream":
            upstream = await client.send(
                client.build_request("GET", path, timeout=httpx.Timeout(15, read=None)),
                stream=True,
            )
            if upstream.status_code != 200:
                content = await upstream.aread()
                await upstream.aclose()
                return Response(content, upstream.status_code, media_type="application/json")

            async def chunks():
                try:
                    async for chunk in upstream.aiter_raw():
                        yield chunk
                except httpx.RequestError:
                    # End the stream cleanly; EventSource reconnects after upstream recovery.
                    return
                finally:
                    await upstream.aclose()

            return StreamingResponse(
                chunks(),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache",
                    "X-Accel-Buffering": "no",
                },
            )
        response = await client.request(
            request.method,
            path,
            params=request.query_params,
            content=await request.body(),
            headers=headers,
        )
        return Response(
            response.content,
            response.status_code,
            headers={
                "Content-Type": response.headers.get("content-type", "application/json"),
                "Cache-Control": "no-store",
            },
        )
    except httpx.RequestError as error:
        service = "Эмулятор" if path.startswith("/demo/") else "Backend"
        raise HTTPException(
            502, f"{service} недоступен. Повторите попытку после восстановления связи."
        ) from error


@app.api_route("/api/v1/{path:path}", methods=["GET", "POST", "PUT"])
async def backend_proxy(path: str, request: Request):
    if not re.fullmatch(
        r"(?:cameras|alerts|batches|settings|model-clock|stream)(?:/[a-zA-Z0-9_-]+)*", path
    ):
        raise HTTPException(404, "Маршрут не найден")
    return await forward(request, request.app.state.backend, f"/api/v1/{path}")


@app.api_route("/demo/{path:path}", methods=["GET", "POST", "PUT"])
async def emulator_proxy(path: str, request: Request):
    if not re.fullmatch(r"telemetry|scenarios/[a-z_]+", path):
        raise HTTPException(404, "Маршрут не найден")
    return await forward(request, request.app.state.emulator, f"/demo/{path}")


app.mount("/", StaticFiles(directory=ROOT / "public", html=True), name="dashboard")
