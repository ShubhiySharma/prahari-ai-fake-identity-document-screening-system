"""Persistent screening jobs and real pipeline stage plans.

The synchronous screening pipeline can take longer than a browser or proxy
request lifetime. Jobs keep the upload and processing decoupled from one HTTP
request so the client can poll status, reconnect after a network drop, and get
the real saved result only after the pipeline completes.
"""

from __future__ import annotations

import copy
import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ACTIVE_STATUSES = frozenset({"queued", "running", "cancelling"})
TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled"})

STAGE_LABELS = {
    "queued": "Queued",
    "preprocessing": "Preparing document image",
    "ocr": "Running OCR",
    "validation": "Validating fields and MRZ",
    "barcode": "Checking barcode consistency",
    "tampering": "Checking tampering cues",
    "face_verification": "Comparing faces",
    "deepfake": "Checking face authenticity",
    "risk_assessment": "Assessing screening risk",
    "saving_result": "Saving result",
    "completed": "Completed",
    "failed": "Failed",
    "cancelled": "Cancelled",
}

INTERRUPTED_MESSAGE = (
    "The server restarted before this screening finished. "
    "Start a new screening."
)


class ScreeningCancelled(Exception):
    """Raised by the pipeline when a job cancellation was requested."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def stage_plan(scan_mode: str, has_selfie: bool = False) -> list[dict[str, str]]:
    """Return the stages this scan mode will actually run, in pipeline order."""
    stages = ["queued", "preprocessing", "ocr", "validation"]
    if scan_mode in {"full", "integrity"}:
        stages.append("barcode")
    stages.append("tampering")
    if scan_mode in {"full", "identity"}:
        if has_selfie:
            stages.append("face_verification")
        stages.append("deepfake")
    stages.extend(["risk_assessment", "saving_result"])
    return [{"key": key, "label": STAGE_LABELS[key]} for key in stages]


class JobStore:
    """Thread-safe job records persisted as JSON files in one directory."""

    def __init__(self, directory: str | Path):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._idempotency: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        for path in sorted(self.directory.glob("*.json")):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(job, dict) or not job.get("job_id"):
                continue
            if job.get("status") in ACTIVE_STATUSES:
                now = _utc_now()
                job.update(
                    {
                        "status": "failed",
                        "stage": "failed",
                        "stage_label": STAGE_LABELS["failed"],
                        "cancel_requested": False,
                        "result_id": None,
                        "error_code": "JOB_INTERRUPTED",
                        "message": INTERRUPTED_MESSAGE,
                        "updated_at": now,
                        "finished_at": now,
                    }
                )
                self._persist(job)
            self._jobs[job["job_id"]] = job
            key = job.get("idempotency_key")
            if isinstance(key, str) and key:
                self._idempotency[key] = job["job_id"]

    def _path(self, job_id: str) -> Path | None:
        if not job_id or Path(job_id).name != job_id:
            return None
        return self.directory / f"{job_id}.json"

    def _persist(self, job: dict[str, Any]) -> None:
        path = self._path(job["job_id"])
        if path is None:
            raise ValueError("Invalid job id")
        temporary = self.directory / f".{job['job_id']}.{uuid.uuid4().hex}.tmp"
        temporary.write_text(
            json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(temporary, path)

    def create(
        self,
        scan_mode: str,
        *,
        has_selfie: bool,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            now = _utc_now()
            job_id = uuid.uuid4().hex
            stages = stage_plan(scan_mode, has_selfie)
            job = {
                "job_id": job_id,
                "idempotency_key": idempotency_key,
                "scan_mode": scan_mode,
                "status": "queued",
                "stage": "queued",
                "stage_label": STAGE_LABELS["queued"],
                "stages": stages,
                "stage_index": 0,
                "total_stages": len(stages),
                "cancel_requested": False,
                "result_id": None,
                "error_code": None,
                "message": None,
                "created_at": now,
                "updated_at": now,
                "started_at": None,
                "stage_started_at": None,
                "finished_at": None,
            }
            self._jobs[job_id] = job
            if idempotency_key:
                self._idempotency[idempotency_key] = job_id
            self._persist(job)
            return copy.deepcopy(job)

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return copy.deepcopy(job) if job is not None else None

    def find_by_idempotency(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            job_id = self._idempotency.get(key)
            if not job_id:
                return None
            job = self._jobs.get(job_id)
            return copy.deepcopy(job) if job is not None else None

    def update_stage(self, job_id: str, stage: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if job["status"] in TERMINAL_STATUSES or job.get("cancel_requested"):
                return copy.deepcopy(job)
            now = _utc_now()
            index = next(
                (
                    position
                    for position, entry in enumerate(job.get("stages", []))
                    if entry.get("key") == stage
                ),
                int(job.get("stage_index", 0)),
            )
            job["stage"] = stage
            job["stage_label"] = STAGE_LABELS.get(stage, stage)
            job["stage_index"] = index
            job["status"] = "running"
            job["updated_at"] = now
            job["stage_started_at"] = now
            if not job.get("started_at"):
                job["started_at"] = now
            self._persist(job)
            return copy.deepcopy(job)

    def request_cancel(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if job["status"] in TERMINAL_STATUSES:
                return copy.deepcopy(job)
            now = _utc_now()
            job["cancel_requested"] = True
            job["updated_at"] = now
            if job["status"] == "queued":
                job.update(
                    {
                        "status": "cancelled",
                        "stage": "cancelled",
                        "stage_label": STAGE_LABELS["cancelled"],
                        "result_id": None,
                        "finished_at": now,
                    }
                )
            else:
                job["status"] = "cancelling"
            self._persist(job)
            return copy.deepcopy(job)

    def mark_cancelled(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if job["status"] == "completed":
                return copy.deepcopy(job)
            now = _utc_now()
            job.update(
                {
                    "status": "cancelled",
                    "stage": "cancelled",
                    "stage_label": STAGE_LABELS["cancelled"],
                    "cancel_requested": True,
                    "result_id": None,
                    "finished_at": now,
                    "updated_at": now,
                }
            )
            self._persist(job)
            return copy.deepcopy(job)

    def complete(self, job_id: str, result_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if job["status"] in TERMINAL_STATUSES:
                return copy.deepcopy(job)
            now = _utc_now()
            if job.get("cancel_requested"):
                job.update(
                    {
                        "status": "cancelled",
                        "stage": "cancelled",
                        "stage_label": STAGE_LABELS["cancelled"],
                        "result_id": None,
                        "finished_at": now,
                        "updated_at": now,
                    }
                )
            else:
                stages = job.get("stages") or []
                job.update(
                    {
                        "status": "completed",
                        "stage": "completed",
                        "stage_label": STAGE_LABELS["completed"],
                        "stage_index": max(0, len(stages) - 1),
                        "result_id": result_id,
                        "finished_at": now,
                        "updated_at": now,
                    }
                )
            self._persist(job)
            return copy.deepcopy(job)

    def fail(
        self, job_id: str, error_code: str, message: str
    ) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if job["status"] in TERMINAL_STATUSES:
                return copy.deepcopy(job)
            now = _utc_now()
            job.update(
                {
                    "status": "failed",
                    "stage": "failed",
                    "stage_label": STAGE_LABELS["failed"],
                    "result_id": None,
                    "error_code": error_code,
                    "message": message,
                    "finished_at": now,
                    "updated_at": now,
                }
            )
            self._persist(job)
            return copy.deepcopy(job)

    def is_cancel_requested(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return True
            return bool(job.get("cancel_requested")) or job.get("status") in {
                "cancelling",
                "cancelled",
            }
