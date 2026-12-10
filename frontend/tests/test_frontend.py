import json
from contextlib import contextmanager

import httpx
import pytest
from fastapi.testclient import TestClient

from frontend.app import app


@pytest.fixture
def client():
    with TestClient(app) as client:
        yield client


@contextmanager
def mock_service(client, name, handler):
    mock = httpx.AsyncClient(base_url=f"http://{name}", transport=httpx.MockTransport(handler))
    previous = getattr(app.state, name)
    setattr(app.state, name, mock)
    try:
        yield
    finally:
        client.portal.call(mock.aclose)
        setattr(app.state, name, previous)


def test_static_dashboard_and_modules_are_available(client):
    page = client.get("/")
    assert page.status_code == 200
    assert 'id="mass-form"' in page.text
    assert "Зарегистрировать партию" in page.text
    for path, content_type in [
        ("/app.js", "javascript"),
        ("/chart.js", "javascript"),
        ("/style.css", "text/css"),
    ]:
        result = client.get(path)
        assert result.status_code == 200
        assert content_type in result.headers["content-type"]
    assert client.get("/health").json() == {"status": "ok"}


def test_backend_proxy_preserves_status_payload(client):
    def upstream(request):
        assert request.url.path == "/api/v1/batches/12/mass-checks"
        assert request.method == "POST"
        assert json.loads(request.content) == {"mass": 97}
        return httpx.Response(201, json={"mass_loss_pct": 3})

    with mock_service(client, "backend", upstream):
        result = client.post("/api/v1/batches/12/mass-checks", json={"mass": 97})
        assert result.status_code == 201
        assert result.json() == {"mass_loss_pct": 3}


def test_query_filters_and_validation_errors_are_relayed(client):
    def upstream(request):
        assert request.url.params["camera_id"] == "2"
        assert request.url.params["status"] == "new"
        return httpx.Response(
            422, json={"detail": [{"loc": ["query", "status"], "msg": "Invalid"}]}
        )

    with mock_service(client, "backend", upstream):
        result = client.get("/api/v1/alerts?camera_id=2&status=new")
        assert result.status_code == 422
        assert result.json()["detail"][0]["loc"] == ["query", "status"]


def test_backend_reads_work_when_emulator_is_unavailable(client):
    def unavailable(request):
        raise httpx.ConnectError("offline", request=request)

    with (
        mock_service(client, "emulator", unavailable),
        mock_service(client, "backend", lambda r: httpx.Response(200, json=[])),
    ):
        assert client.get("/demo/telemetry").status_code == 502
        assert client.get("/api/v1/cameras").json() == []
        assert client.get("/").status_code == 200


def test_only_emulator_controls_are_forwarded_to_emulator(client):
    def upstream(request):
        assert request.url.path == "/demo/telemetry"
        assert json.loads(request.content) == {"running": False}
        return httpx.Response(200, json={"running": False})

    with mock_service(client, "emulator", upstream):
        assert client.put("/demo/telemetry", json={"running": False}).json() == {"running": False}
        assert client.get("/demo/settings").status_code == 404
        assert client.get("/api/v1/not-allowed").status_code == 404


def test_sse_content_is_streamed_through_gateway(client):
    class Events(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'event: snapshot\ndata: {"cameras": []}\n\n'

    def upstream(request):
        assert request.url.path == "/api/v1/stream"
        return httpx.Response(200, stream=Events(), headers={"Content-Type": "text/event-stream"})

    with mock_service(client, "backend", upstream):
        result = client.get("/api/v1/stream")
        assert result.status_code == 200
        assert "text/event-stream" in result.headers["content-type"]
        assert "event: snapshot" in result.text
        assert result.headers["cache-control"] == "no-cache"


def test_broken_upstream_stream_ends_cleanly_for_eventsource_retry(client):
    class BrokenEvents(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'event: snapshot\ndata: {"cameras": []}\n\n'
            raise httpx.ReadError("upstream restarted")

    with mock_service(client, "backend", lambda r: httpx.Response(200, stream=BrokenEvents())):
        result = client.get("/api/v1/stream")
        assert result.status_code == 200
        assert "event: snapshot" in result.text
