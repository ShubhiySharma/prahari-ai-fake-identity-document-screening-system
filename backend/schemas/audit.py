from __future__ import annotations

from pydantic import BaseModel, Field


class AuditRun(BaseModel):
    result_id: str
    created_at: str
    mode: str | None = None
    risk_level: str | None = None
    risk_score: int | None = None
    requires_manual_review: bool | None = None
    tampering_status: str | None = None
    identity_status: str | None = None
    deepfake_status: str | None = None
    validation_status: str | None = None
    error_code: str | None = None
    request_id: str | None = None


class AuditRunsResponse(BaseModel):
    items: list[AuditRun]
    limit: int = Field(ge=1, le=200)
    offset: int = Field(ge=0)
    total: int = Field(ge=0)
