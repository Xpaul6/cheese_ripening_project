from datetime import date
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, Field, FiniteFloat, model_validator

from backend.app.schemas.telemetry import ModelTime, utc_time

Risk = Literal["low", "medium", "high"]


class FactorOut(BaseModel):
    feature: str
    label: str | None = None
    impact: FiniteFloat
    value: FiniteFloat | None = None
    unit: str | None = None
    direction: Literal["increases_risk", "decreases_risk"] | None = None


class PredictionOut(BaseModel):
    batch_id: int
    computed_at: Annotated[AwareDatetime, AfterValidator(utc_time)]
    ready_date: date
    days_left: int = Field(ge=0)
    risk_level: Risk
    probabilities: dict[Risk, Annotated[FiniteFloat, Field(ge=0, le=1)]]
    top_factors: list[FactorOut] = Field(max_length=3)
    model_version: str = "unknown"

    @model_validator(mode="after")
    def validate_probabilities(self):
        if set(self.probabilities) != {"low", "medium", "high"}:
            raise ValueError("Нужны вероятности всех трёх классов")
        if abs(sum(self.probabilities.values()) - 1) > 1e-5:
            raise ValueError("Сумма вероятностей должна быть равна 1")
        if self.probabilities[self.risk_level] < max(self.probabilities.values()) - 1e-8:
            raise ValueError("Класс риска не соответствует вероятностям")
        return self


class MassCheckIn(BaseModel):
    measured_at: ModelTime | None = None
    mass: Annotated[FiniteFloat, Field(gt=0)]
