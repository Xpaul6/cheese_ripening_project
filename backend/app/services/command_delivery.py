import logging
import os

import httpx
from sqlalchemy import literal, select, text, union_all, update
from sqlalchemy.orm import sessionmaker

from backend.app.models.control import Command
from backend.app.schemas.telemetry import CommandEvent

logger = logging.getLogger(__name__)
# Transaction-level advisory lock serializes delivery across backend workers.
DELIVERY_LOCK = 824915


def dispatch_pending(sessions: sessionmaker) -> None:
    base_url = os.getenv("EMULATOR_URL", "http://127.0.0.1:8002")
    with sessions.begin() as session:
        if not session.scalar(
            text("SELECT pg_try_advisory_xact_lock(:key, hashtext(current_schema()))"),
            {"key": DELIVERY_LOCK},
        ):
            return

        issued = select(
            Command.id,
            Command.camera_id,
            Command.type,
            Command.issued_at.label("ts"),
            literal(True).label("enabled"),
        ).where(Command.issued_delivered.is_(False))
        released = select(
            Command.id,
            Command.camera_id,
            Command.type,
            Command.released_at.label("ts"),
            literal(False).label("enabled"),
        ).where(Command.released_at.is_not(None), Command.released_delivered.is_(False))
        queue = union_all(issued, released).subquery()
        events = session.execute(
            select(queue).order_by(queue.c.ts, queue.c.enabled, queue.c.id).limit(12)
        ).all()
        if not events:
            return

        acknowledged: dict[int, dict[str, bool]] = {}
        with httpx.Client(base_url=base_url, timeout=0.5) as client:
            for event in events:
                payload = CommandEvent(
                    command_id=event.id,
                    type=event.type,
                    enabled=event.enabled,
                    ts=event.ts,
                )
                try:
                    send_command(client, event.camera_id, payload)
                except httpx.HTTPError as error:
                    logger.warning("Emulator command %s deferred: %s", event.id, error)
                    break
                column = "issued_delivered" if event.enabled else "released_delivered"
                acknowledged.setdefault(event.id, {})[column] = True
        # The ingest flush updates existing command rows in primary-key order.
        for command_id, fields in sorted(acknowledged.items()):
            session.execute(update(Command).where(Command.id == command_id).values(**fields))


def send_command(client: httpx.Client, camera_id: int, payload: CommandEvent) -> None:
    response = client.post(f"/emu/{camera_id}/command", json=payload.model_dump(mode="json"))
    response.raise_for_status()
