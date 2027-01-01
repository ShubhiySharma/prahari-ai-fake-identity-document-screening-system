from __future__ import annotations
import asyncio
import json
import logging
import os
import re
import shutil
import tempfile
import threading
from datetime import datetime, timezone
from typing import Literal
from backend.core.executor import analysis_lifespan, run_analysis
import uuid
from pathlib import Path
import cv2
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from PIL import Image, UnidentifiedImageError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.requests import Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from backend.core.config import (
    CORS_ORIGINS,
    FRONTEND,
    JOBS,
    MAX_IMAGE_DIMENSION,
    MAX_IMAGE_PIXELS,
    MAX_UPLOAD_BYTES,
    RESULTS,
    UPLOADS,
    ROOT,
    engine_availability,
    runtime_mode,
)
from backend.core.errors import ErrorCode, log_failure, public_message
from backend.core.auth import require_api_key

logger = logging.getLogger(__name__)
from backend.schemas.audit import AuditRunsResponse
from backend.schemas.results import AnalysisResponse, ScreeningJobResponse
from backend.services import audit_store, reports
from backend.services.preprocessing import preprocess
from backend.services.ocr_service import extract_fields
from backend.services.validation import validate
from backend.services.barcode_service import screen_barcode
from backend.services.forensics import analyze_metadata, analyze_tampering
from backend.services.risk import assess_risk, score
from backend.services.screening_jobs import (
    INTERRUPTED_MESSAGE,
    JobStore,
    ScreeningCancelled,
)

app = FastAPI(lifespan=analysis_lifespan, title="AI-Based Fake Identity & Document Screening", version="0.1.0", description="Research/hackathon prototype. Results are screening cues, never an authenticity determination.")
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "X-API-Key", "Idempotency-Key"],
)
app.mount("/static", StaticFiles(directory=str(FRONTEND)), name="static")
# The dashboard uses root-relative /css and /js paths so the same files work on
# Cloudflare Pages and when FastAPI serves the full application.
app.mount("/css", StaticFiles(directory=str(FRONTEND / "css")), name="css")
app.mount("/js", StaticFiles(directory=str(FRONTEND / "js")), name="js")
app.mount("/demo", StaticFiles(directory=str(ROOT / "datasets" / "demo")), name="demo")

job_store = JobStore(JOBS)
_IDEMPOTENCY_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")

ALLOWED_TYPES = {"image/jpeg", "image/png", "image/webp"}
UPLOAD_CHUNK_SIZE = 64 * 1024
IMAGE_MAGIC = {
    "image/jpeg": lambda head: head.startswith(b"\xff\xd8\xff"),
    "image/png": lambda head: head.startswith(b"\x89PNG\r\n\x1a\n"),
    "image/webp": lambda head: len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP",
}

@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    # Log the traceback server-side; the client only gets a stable code
    # and a fixed message, never exception text or paths. Deliberate
    # HTTPExceptions keep their own handler/status and never reach here.
    log_failure(logger, ErrorCode.INTERNAL_ERROR,
                f"Unhandled error on {request.method} {request.url.path}")
    return JSONResponse(
        status_code=500,
        content={
            "error_code": ErrorCode.INTERNAL_ERROR.value,
            "message": public_message(ErrorCode.INTERNAL_ERROR),
        },
    )

@app.get("/", include_in_schema=False)
def dashboard(): return FileResponse(FRONTEND / "index.html")

@app.get("/api/health")
def health():
    mode = runtime_mode()
    message = (
        "Service is running. Demo results are not trained-model predictions."
        if mode == "DEMO"
        else "Service is running in AI MODEL mode (DEMO_MODE=false)."
    )
    return {"status": "ok", "mode": mode, "message": message,
            "engines": engine_availability(),
            "max_upload_bytes": MAX_UPLOAD_BYTES}

def _validate_image_file(destination: Path) -> None:
    """Check dimensions and readable pixels before OpenCV processing."""
    try:
        with Image.open(destination) as image:
            width, height = image.size
            if (
                width <= 0
                or height <= 0
                or width > MAX_IMAGE_DIMENSION
                or height > MAX_IMAGE_DIMENSION
                or width * height > MAX_IMAGE_PIXELS
            ):
                raise HTTPException(422, "Image dimensions or pixel count exceed the allowed limit.")
            image.load()
    except HTTPException:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError):
        raise HTTPException(422, "The uploaded file is not a readable image.") from None


def _validate_and_decode_image(destination: Path) -> None:
    """Validate dimensions/pixels with Pillow and readability with OpenCV."""
    _validate_image_file(destination)
    if cv2.imread(str(destination)) is None:
        raise HTTPException(422, "The uploaded file is not a readable image.")


async def save_image(file: UploadFile) -> Path:
    if file.content_type not in ALLOWED_TYPES:
        raise HTTPException(415, "Upload a PNG, JPEG, or WebP image.")
    content_type = file.content_type
    image_id = uuid.uuid4().hex
    suffix = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}[content_type]
    destination = UPLOADS / f"{image_id}{suffix}"
    UPLOADS.mkdir(parents=True, exist_ok=True)
    head = bytearray()
    total = 0
    try:
        with destination.open("wb") as output:
            while True:
                chunk = await file.read(UPLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, f"Image must be between 1 byte and {MAX_UPLOAD_BYTES // 1024 // 1024} MB.")
                if len(head) < 12:
                    head.extend(chunk[: 12 - len(head)])
                output.write(chunk)
        if total == 0:
            raise HTTPException(413, f"Image must be between 1 byte and {MAX_UPLOAD_BYTES // 1024 // 1024} MB.")
        if not IMAGE_MAGIC[content_type](bytes(head)):
            raise HTTPException(415, "File content does not match the declared image type.")
        await run_analysis(app, _validate_and_decode_image, destination)
    except HTTPException:
        destination.unlink(missing_ok=True)
        raise
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return destination

def _first_error_code(*payloads) -> str | None:
    for payload in payloads:
        if isinstance(payload, dict) and payload.get("error_code"):
            return str(payload["error_code"])
    return None


def _audit_metadata(result_id: str, result: AnalysisResponse, risk_assessment: dict) -> dict:
    """Whitelisted, non-sensitive metadata for the SQLite audit index."""
    signals = risk_assessment.get("signals") or {}
    validation_status = None
    if isinstance(result.evidence_breakdown, dict):
        validation_status = (result.evidence_breakdown.get("validation") or {}).get("status")
    return {
        "result_id": result_id,
        "mode": result.mode,
        "risk_level": result.screening_risk,
        "risk_score": result.risk_score,
        "requires_manual_review": result.requires_manual_review,
        "tampering_status": signals.get("tampering"),
        "identity_status": signals.get("identity"),
        "deepfake_status": signals.get("deepfake"),
        "validation_status": validation_status,
        "error_code": _first_error_code(result.face_match, result.deepfake, result.ocr),
    }


def public_file(path: Path) -> str: return f"/api/files/{path.name}"


def _cleanup_artifacts(paths: list[Path | None]) -> None:
    """Remove per-request files without masking the triggering error."""
    for path in paths:
        if path is None:
            continue
        try:
            path.unlink(missing_ok=True)
        except Exception:
            logger.warning("Failed to remove artifact %s", path.name, exc_info=True)


def _atomic_write_text(target: Path, content: str, created_artifacts: list[Path]) -> None:
    """Write content to a same-directory temp file and publish it atomically."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, raw_tmp = tempfile.mkstemp(
        prefix=f".{target.stem}_",
        suffix=".tmp",
        dir=str(target.parent),
    )
    tmp_path = Path(raw_tmp)
    created_artifacts.append(tmp_path)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except Exception:
        _cleanup_artifacts([tmp_path])
        raise


def _write_image_or_raise(path: Path, image_data, created_artifacts: list[Path]) -> None:
    """Persist a generated OpenCV image and raise if writing fails."""
    path.parent.mkdir(parents=True, exist_ok=True)
    created_artifacts.append(path)
    if not cv2.imwrite(str(path), image_data):
        raise OSError(f"Failed to write image artifact {path.name}")


@app.get("/api/files/{filename}", include_in_schema=False, dependencies=[Depends(require_api_key)])
def files(filename: str):
    path = RESULTS / Path(filename).name
    if not path.is_file(): raise HTTPException(404, "Result image not found.")
    return FileResponse(path)

@app.post("/api/analyze", response_model=AnalysisResponse, dependencies=[Depends(require_api_key)])
async def analyze(
    document: UploadFile = File(...),
    selfie: UploadFile | None = File(None),
    scan_mode: Literal["quick", "full", "identity", "integrity"] = Form("full"),
):
    if scan_mode == "identity" and selfie is None:
        raise HTTPException(422, "Identity Verification mode requires a reference face image.")
    original_path = await save_image(document)
    selfie_path: Path | None = None
    try:
        if selfie and scan_mode in {"full", "identity"}:
            selfie_path = await save_image(selfie)
        return await run_analysis(app, analyze_sync, original_path, selfie_path, scan_mode)
    except Exception:
        _cleanup_artifacts([original_path, selfie_path])
        raise


def _job_payload(job: dict) -> dict:
    keys = (
        "job_id",
        "status",
        "stage",
        "stage_label",
        "stages",
        "stage_index",
        "total_stages",
        "scan_mode",
        "created_at",
        "updated_at",
        "started_at",
        "stage_started_at",
        "finished_at",
        "result_id",
        "cancel_requested",
        "error_code",
        "message",
    )
    payload = {key: job.get(key) for key in keys}
    job_id = job["job_id"]
    payload["status_url"] = f"/api/screening/jobs/{job_id}"
    payload["result_url"] = f"/api/screening/jobs/{job_id}/result"
    payload["cancel_url"] = f"/api/screening/jobs/{job_id}/cancel"
    return payload


def _execute_screening_job(job_id, original_path, selfie_path, scan_mode):
    def report(stage):
        job_store.update_stage(job_id, stage)

    def cancelled():
        return job_store.is_cancel_requested(job_id)

    return analyze_sync(
        original_path,
        selfie_path,
        scan_mode,
        progress=report,
        cancel=cancelled,
    )


_background_job_tasks: set = set()


def _schedule_screening_job(job_id, original_path, selfie_path, scan_mode):
    async def runner():
        try:
            result = await run_analysis(
                app,
                _execute_screening_job,
                job_id,
                original_path,
                selfie_path,
                scan_mode,
            )
        except ScreeningCancelled:
            _cleanup_artifacts([original_path, selfie_path])
            job_store.mark_cancelled(job_id)
            return
        except asyncio.CancelledError:
            _cleanup_artifacts([original_path, selfie_path])
            job_store.fail(job_id, "JOB_INTERRUPTED", INTERRUPTED_MESSAGE)
            raise
        except Exception:
            _cleanup_artifacts([original_path, selfie_path])
            logger.exception("Screening job %s failed", job_id)
            job_store.fail(
                job_id,
                ErrorCode.INTERNAL_ERROR.value,
                public_message(ErrorCode.INTERNAL_ERROR),
            )
            return

        result_id = getattr(result, "id", None)
        if not isinstance(result_id, str) and isinstance(result, dict):
            result_id = result.get("id")
        if not result_id:
            job_store.fail(
                job_id,
                ErrorCode.INTERNAL_ERROR.value,
                public_message(ErrorCode.INTERNAL_ERROR),
            )
            return
        result_path = RESULTS / f"{Path(result_id).name}.json"
        if not result_path.is_file():
            job_store.fail(
                job_id,
                ErrorCode.INTERNAL_ERROR.value,
                public_message(ErrorCode.INTERNAL_ERROR),
            )
            return
        final_job = job_store.complete(job_id, result_id)
        if final_job and final_job.get("status") == "cancelled":
            result_path.unlink(missing_ok=True)

    task = asyncio.create_task(runner())
    _background_job_tasks.add(task)
    task.add_done_callback(_background_job_tasks.discard)


@app.post(
    "/api/screening/jobs",
    status_code=202,
    response_model=ScreeningJobResponse,
    dependencies=[Depends(require_api_key)],
)
async def create_screening_job(
    document: UploadFile = File(...),
    selfie: UploadFile | None = File(None),
    scan_mode: Literal["quick", "full", "identity", "integrity"] = Form("full"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    if scan_mode == "identity" and selfie is None:
        raise HTTPException(422, "Identity Verification mode requires a reference face image.")
    key = idempotency_key.strip() if isinstance(idempotency_key, str) else None
    if key == "":
        key = None
    if key is not None and not _IDEMPOTENCY_PATTERN.fullmatch(key):
        raise HTTPException(
            422,
            "Idempotency-Key must be 1 to 128 characters using letters, digits, "
            "dot, colon, underscore, or hyphen.",
        )
    lock = getattr(app.state, "submission_lock", None)
    if lock is None:
        raise HTTPException(503, "Screening service is not ready.")
    async with lock:
        if key:
            existing = job_store.find_by_idempotency(key)
            if existing is not None:
                if existing.get("scan_mode") != scan_mode:
                    raise HTTPException(
                        409,
                        "Idempotency-Key was already used for a different screening mode.",
                    )
                return JSONResponse(status_code=202, content=_job_payload(existing))
        original_path = None
        selfie_path = None
        try:
            original_path = await save_image(document)
            if selfie and scan_mode in {"full", "identity"}:
                selfie_path = await save_image(selfie)
            job = job_store.create(
                scan_mode,
                has_selfie=selfie_path is not None,
                idempotency_key=key,
            )
        except Exception:
            if original_path is not None:
                original_path.unlink(missing_ok=True)
            if selfie_path is not None:
                selfie_path.unlink(missing_ok=True)
            raise
        try:
            _schedule_screening_job(job["job_id"], original_path, selfie_path, scan_mode)
        except Exception:
            if original_path is not None:
                original_path.unlink(missing_ok=True)
            if selfie_path is not None:
                selfie_path.unlink(missing_ok=True)
            job_store.fail(
                job["job_id"],
                ErrorCode.INTERNAL_ERROR.value,
                public_message(ErrorCode.INTERNAL_ERROR),
            )
            raise
        return JSONResponse(status_code=202, content=_job_payload(job))


@app.get(
    "/api/screening/jobs/{job_id}",
    response_model=ScreeningJobResponse,
    dependencies=[Depends(require_api_key)],
)
def get_screening_job(job_id: str):
    job = job_store.get(Path(job_id).name)
    if job is None or job.get("job_id") != job_id:
        raise HTTPException(404, "Screening job not found.")
    return _job_payload(job)


@app.get(
    "/api/screening/jobs/{job_id}/result",
    response_model=AnalysisResponse,
    dependencies=[Depends(require_api_key)],
)
def get_screening_job_result(job_id: str):
    job = job_store.get(Path(job_id).name)
    if job is None or job.get("job_id") != job_id:
        raise HTTPException(404, "Screening job not found.")
    if job.get("status") in {"failed", "cancelled"}:
        raise HTTPException(409, "Screening job did not complete successfully.")
    if job.get("status") != "completed" or not job.get("result_id"):
        raise HTTPException(409, "Screening job is not complete yet.")
    result_path = RESULTS / f"{Path(job['result_id']).name}.json"
    if not result_path.is_file():
        raise HTTPException(503, "Saved screening result is unavailable.")
    try:
        return json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.exception("Stored result could not be read for job %s", job_id)
        raise HTTPException(503, "Saved screening result could not be read.") from None


@app.post(
    "/api/screening/jobs/{job_id}/cancel",
    response_model=ScreeningJobResponse,
    dependencies=[Depends(require_api_key)],
)
def cancel_screening_job(job_id: str):
    job = job_store.get(Path(job_id).name)
    if job is None or job.get("job_id") != job_id:
        raise HTTPException(404, "Screening job not found.")
    updated = job_store.request_cancel(job_id)
    if updated is None:
        raise HTTPException(404, "Screening job not found.")
    return _job_payload(updated)


# Shared model instances have not been certified for concurrent inference.
_model_lock = threading.Lock()


def guarded(function, *args):
    with _model_lock:
        return function(*args)


def _skipped_barcode():
    return {
        "detected": False,
        "symbology": None,
        "raw_value": None,
        "matches_ocr_id": None,
        "status": "skipped",
        "optional_decoder_available": None,
        "note": "Barcode screening was not requested for this scan mode.",
    }


def _skipped_deepfake():
    return {
        "status": "NOT_CHECKED",
        "prediction": "NOT CHECKED",
        "manipulation_probability_estimate": None,
        "face_count": 0,
        "face_detected": False,
        "note": "Face authenticity analysis was not requested for this scan mode.",
    }


def analyze_sync(
    original_path,
    selfie_path,
    scan_mode="full",
    progress=None,
    cancel=None,
):
    def run_stage(stage):
        if cancel is not None and cancel():
            raise ScreeningCancelled()
        if progress is not None:
            progress(stage)

    image_id = uuid.uuid4().hex
    created_at = datetime.now(timezone.utc).isoformat()
    created_artifacts: list[Path] = []
    try:
        run_stage("preprocessing")
        image = cv2.imread(str(original_path))
        processed = preprocess(image)
        processed_path = RESULTS / f"{image_id}_processed.jpg"
        _write_image_or_raise(processed_path, processed, created_artifacts)
        run_stage("ocr")
        ocr = guarded(extract_fields, str(processed_path))
        run_stage("validation")
        validation = validate(ocr)

        # Modes only skip work they explicitly do not request. Full remains the
        # backwards-compatible default and runs every available signal.
        if scan_mode in {"full", "integrity"}:
            run_stage("barcode")
            barcode = screen_barcode(image, ocr)
        else:
            barcode = _skipped_barcode()
        if barcode.get("matches_ocr_id") is False:
            validation['checks'].append({'rule': 'Barcode matches OCR identifier', 'status': 'WARNING'})
            validation['reasons'].append('Barcode payload differs from the OCR identifier; review manually.')
            if validation['status'] == 'PASS':
                validation['status'] = 'WARNING'
        run_stage("tampering")
        tampering, overlay = analyze_tampering(processed)
        # Metadata is read from the untouched original upload, not the enhanced copy.
        if isinstance(tampering, dict):
            tampering["metadata"] = analyze_metadata(original_path)
        heatmap_path = RESULTS / f"{image_id}_heatmap.jpg"
        _write_image_or_raise(heatmap_path, overlay, created_artifacts)

        want_deepfake = scan_mode in {"full", "identity"}
        face_match = None
        if selfie_path and want_deepfake:
            # When a selfie is present, face authenticity is assessed on the live
            # selfie (the biometric check). Do not run the document deepfake pass
            # first because its result would be overwritten.
            from backend.services.deepfake_service import analyze_deepfake
            from backend.services.face_match_service import verify_faces
            selfie_img = cv2.imread(str(selfie_path))
            run_stage("face_verification")
            face_match = guarded(verify_faces, image, selfie_img)
            run_stage("deepfake")
            deepfake = guarded(analyze_deepfake, selfie_img)
        elif want_deepfake:
            from backend.services.deepfake_service import analyze_deepfake
            run_stage("deepfake")
            deepfake = guarded(analyze_deepfake, processed)
        else:
            deepfake = _skipped_deepfake()

        run_stage("risk_assessment")
        risk_assessment = assess_risk(
            tampering=tampering,
            identity=face_match,
            deepfake=deepfake,
            validation=validation,
        )
        result = AnalysisResponse(
            id=image_id,
            created_at=created_at,
            scan_mode=scan_mode,
            mode=runtime_mode(),
            screening_risk=risk_assessment["risk_level"],
            risk_score=risk_assessment["risk_score"],
            verdict=risk_assessment.get("verdict"),
            verdict_explanation=risk_assessment.get("verdict_explanation"),
            reasons=risk_assessment["reasons"],
            ocr=ocr,
            barcode=barcode,
            validation=validation,
            tampering=tampering,
            deepfake=deepfake,
            face_match=face_match,
            evidence_breakdown=risk_assessment.get("evidence_breakdown"),
            summary_explanation=risk_assessment.get("summary_explanation"),
            recommended_action=risk_assessment.get("recommended_action"),
            requires_manual_review=risk_assessment.get("requires_manual_review"),
            images={
                "original": public_file(original_path) if original_path.parent == RESULTS else f"/api/upload/{original_path.name}",
                "processed": public_file(processed_path),
                "heatmap": public_file(heatmap_path),
            },
            disclaimer="Research/hackathon prototype. This assessment is not government verification or a legal determination of document authenticity.",
        )
        run_stage("saving_result")
        result_json = result.model_dump_json(indent=2, exclude={'barcode': {'raw_value'}})
        result_path = RESULTS / f"{image_id}.json"
        _atomic_write_text(result_path, result_json, created_artifacts)
    except BaseException:
        _cleanup_artifacts(created_artifacts)
        raise
    try:
        audit_store.record_run(_audit_metadata(image_id, result, risk_assessment))
    except Exception:
        logger.exception("Audit metadata could not be recorded for result %s", image_id)
    return result


@app.get("/api/audit/runs", response_model=AuditRunsResponse, dependencies=[Depends(require_api_key)])
def audit_runs(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    q: str | None = Query(None, max_length=128),
    risk_level: str | None = Query(None),
    manual_review: bool | None = Query(None),
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
):
    try:
        return audit_store.list_runs(
            limit=limit,
            offset=offset,
            query=q,
            risk_level=risk_level,
            requires_manual_review=manual_review,
            date_from=date_from,
            date_to=date_to,
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    except Exception:
        logger.exception("Audit index could not be read")
        raise HTTPException(503, "Audit index is unavailable.") from None


@app.get("/api/report/{result_id}", dependencies=[Depends(require_api_key)])
def screening_report(
    result_id: str,
    format: Literal["json", "pdf"] = Query("json"),
):
    safe_id = Path(result_id).name
    path = RESULTS / f"{safe_id}.json"
    if not path.is_file():
        raise HTTPException(404, "Analysis result not found.")
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.exception("Stored result could not be read for report %s", safe_id)
        raise HTTPException(503, "Stored result could not be read.") from None

    fallback_created_at = datetime.fromtimestamp(
        path.stat().st_mtime, tz=timezone.utc
    ).isoformat()
    image_files = reports.resolve_image_files(
        result.get("images"), results_dir=RESULTS, uploads_dir=UPLOADS
    )
    available = {kind: kind in image_files for kind in ("original", "processed", "heatmap")}
    report = reports.build_report(
        result,
        created_at=result.get("created_at") or fallback_created_at,
        available_images=available,
    )
    download_name = f"prahari_report_{safe_id[:8]}"
    if format == "json":
        return JSONResponse(
            report,
            headers={"Content-Disposition": f'attachment; filename="{download_name}.json"'},
        )
    try:
        pdf = reports.render_pdf(report, image_files)
    except Exception:
        logger.exception("PDF report could not be generated for %s", safe_id)
        raise HTTPException(503, "PDF report could not be generated.") from None
    return Response(
        pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{download_name}.pdf"'},
    )

@app.get("/api/upload/{filename}", include_in_schema=False, dependencies=[Depends(require_api_key)])
def upload_file(filename: str):
    path = UPLOADS / Path(filename).name
    if not path.is_file(): raise HTTPException(404, "Upload not found.")
    return FileResponse(path)

async def _run_with_single_upload(document: UploadFile, fn, *prefix_args):
    path = await save_image(document)
    try:
        return await run_analysis(app, fn, *prefix_args, path)
    except Exception:
        _cleanup_artifacts([path])
        raise


async def _run_with_document_and_selfie(document: UploadFile, selfie: UploadFile):
    doc_path = await save_image(document)
    selfie_path: Path | None = None
    try:
        selfie_path = await save_image(selfie)
        return await run_analysis(app, identity_sync, doc_path, selfie_path)
    except Exception:
        _cleanup_artifacts([doc_path, selfie_path])
        raise


@app.post("/api/ocr", dependencies=[Depends(require_api_key)])
async def ocr(document: UploadFile = File(...)):
    path = await save_image(document)
    try:
        return await run_analysis(app, guarded, extract_fields, str(path))
    except Exception:
        _cleanup_artifacts([path])
        raise

@app.post("/api/tampering", dependencies=[Depends(require_api_key)])
async def tampering(document: UploadFile = File(...)):
    return await _run_with_single_upload(document, tampering_sync)


def tampering_sync(path):
    data, _ = analyze_tampering(cv2.imread(str(path)))
    return data

@app.post("/api/deepfake", dependencies=[Depends(require_api_key)])
async def deepfake(document: UploadFile = File(...)):
    return await _run_with_single_upload(document, deepfake_sync)


def deepfake_sync(path):
    from backend.services.deepfake_service import analyze_deepfake
    return guarded(analyze_deepfake, cv2.imread(str(path)))

@app.post("/api/face-match", dependencies=[Depends(require_api_key)])
async def face_match(document: UploadFile = File(...), selfie: UploadFile = File(...)):
    return await _run_with_document_and_selfie(document, selfie)

@app.post("/api/v2/verify-identity", dependencies=[Depends(require_api_key)])
async def verify_identity_v2_endpoint(document: UploadFile = File(...), selfie: UploadFile = File(...)):
    return await _run_with_document_and_selfie(document, selfie)

def identity_sync(doc_path, selfie_path):
    from backend.services.face_match_service import verify_faces
    return guarded(verify_faces, cv2.imread(str(doc_path)), cv2.imread(str(selfie_path)))


@app.get("/api/result/{result_id}", response_model=AnalysisResponse, dependencies=[Depends(require_api_key)])
def get_result(result_id: str):
    path = RESULTS / f"{Path(result_id).name}.json"
    if not path.is_file(): raise HTTPException(404, "Analysis result not found.")
    return json.loads(path.read_text(encoding="utf-8"))

@app.post("/api/train/evaluate", dependencies=[Depends(require_api_key)])
def evaluate():
    return {"status": "baseline only", "message": "Run scripts/evaluate.py after generating data and training model weights. No metrics are fabricated by this API."}
