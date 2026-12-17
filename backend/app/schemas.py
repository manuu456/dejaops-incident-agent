from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class IncidentCreate(BaseModel):
    service: str = Field(min_length=2, max_length=128)
    environment: str = Field(default="production", max_length=64)
    title: str = Field(min_length=3, max_length=256)
    symptoms: str = Field(min_length=3, max_length=20_000)
    logs: str = Field(default="", max_length=100_000)


class IncidentResponse(BaseModel):
    id: str
    display_id: str
    service: str
    environment: str
    title: str
    symptoms: str
    status: str
    cause: str | None
    created_at: datetime


class DecisionCreate(BaseModel):
    decision: str = Field(pattern="^(accepted|rejected)$")
    recommendation_id: str | None = Field(default=None, max_length=36)
    recommendation: str = Field(max_length=1000)
    cause: str = Field(max_length=128)


class ResolveCreate(BaseModel):
    cause: str = Field(min_length=2, max_length=128)
    action: str = Field(min_length=2, max_length=256)
    result: str = Field(pattern="^(worked|failed)$")
    notes: str = Field(default="", max_length=5000)
    mode: Literal["approved", "manual"] = "approved"
    reason: str = Field(default="", max_length=5000)
    recommendation_id: str | None = Field(default=None, max_length=36)

    @model_validator(mode="after")
    def verify_manual_reason(self):
        if self.mode == "manual" and len(self.reason.strip()) < 10:
            raise ValueError("Provide at least 10 characters for the manual outcome reason")
        if len(self.cause.strip()) < 2 or len(self.action.strip()) < 2:
            raise ValueError("Provide a confirmed cause and action taken")
        return self
