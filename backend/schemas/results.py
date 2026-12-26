from typing import Any
from pydantic import BaseModel, Field


class ScreeningJobStage(BaseModel):
    key: str
    label: str


class ScreeningJobResponse(BaseModel):
    job_id: str
    status: str
    stage: str
    stage_label: str
    stages: list[ScreeningJobStage]
    stage_index: int = Field(ge=0)
    total_stages: int = Field(ge=0)
    scan_mode: str
    created_at: str
    updated_at: str
    started_at: str | None = None
    stage_started_at: str | None = None
    finished_at: str | None = None
    result_id: str | None = None
    cancel_requested: bool = False
    error_code: str | None = None
    message: str | None = None
    status_url: str
    result_url: str
    cancel_url: str


class AnalysisResponse(BaseModel):
    id: str
    created_at: str | None = None
    scan_mode: str | None = None
    mode: str
    screening_risk: str
    risk_score: int = Field(ge=0, le=100)
    verdict: str | None = None
    verdict_explanation: str | None = None
    reasons: list[str]
    ocr: dict[str, Any]
    barcode: dict[str, Any] | None = None
    validation: dict[str, Any]
    tampering: dict[str, Any]
    deepfake: dict[str, Any]
    deepfake_document: dict[str, Any] | None = None
    deepfake_selfie: dict[str, Any] | None = None
    deepfake_source: str | None = None
    face_match: dict[str, Any] | None = None
    evidence_breakdown: dict[str, Any] | None = None
    summary_explanation: str | None = None
    recommended_action: str | None = None
    requires_manual_review: bool | None = None
    images: dict[str, str]
    disclaimer: str
