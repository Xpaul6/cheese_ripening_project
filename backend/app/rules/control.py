from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models.control import Command
from backend.app.models.telemetry import Regime
from backend.app.schemas.telemetry import ReadingIn


class ControlRules:
    def __init__(self, session: Session):
        self.active = {
            (row.camera_id, row.type): row
            for row in session.scalars(select(Command).where(Command.released_at.is_(None)))
        }
        self.created: list[Command] = []

    def apply_reading(self, reading: ReadingIn, regime: Regime) -> None:
        self.apply_parameter(
            reading,
            reading.temperature,
            regime.temp_min,
            regime.temp_max,
            "heat",
            "cool",
        )
        self.apply_parameter(
            reading,
            reading.humidity,
            regime.rh_min,
            regime.rh_max,
            "humidify",
            "dehumidify",
        )

    def apply_parameter(
        self,
        reading: ReadingIn,
        value: float,
        minimum: float,
        maximum: float,
        low_command: str,
        high_command: str,
    ) -> None:
        desired = None
        if value < minimum:
            desired = low_command
        elif value > maximum:
            desired = high_command
        for command_type in (low_command, high_command):
            key = (reading.camera_id, command_type)
            if command_type == desired:
                if key not in self.active:
                    command = Command(
                        camera_id=reading.camera_id, type=command_type, issued_at=reading.ts
                    )
                    self.active[key] = command
                    self.created.append(command)
            else:
                command = self.active.pop(key, None)
                if command is not None:
                    command.released_at = reading.ts
