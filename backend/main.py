from __future__ import annotations
import json
import logging
import shutil
import uuid
from pathlib import Path
import cv2
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.requests import Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from backend.core.config import FRONTEND, MAX_UPLOAD_BYTES, RESULTS, UPLOADS, ROOT, engine_availability, runtime_mode
from backend.core.errors import ErrorCode, log_failure, public_message

logger = logging.getLogger(__name__)
from backend.schemas.audit import AuditRunsResponse
from backend.schemas.results import AnalysisResponse
from backend.services import audit_store
from backend.services.preprocessing import preprocess
from backend.services.ocr_service import extract_fields
from backend.services.validation import validate
from backend.services.forensics import analyze_tampering
from backend.services.risk import assess_risk, score

app = FastAPI(title="AI-Based Fake Identity & Document Screening", version="0.1.0", description="Research/hackathon prototype. Results are screening cues, never an authenticity determination.")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.mount("/static", StaticFiles(directory=str(FRONTEND)), name="static")
app.mount("/demo", StaticFiles(directory=str(ROOT / "datasets" / "demo")), name="demo")

ALLOWED_TYPES = {"image/jpeg", "image/png", "image/webp"}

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
            "engines": engine_availability()}

async def save_image(file: UploadFile) -> Path:
    if file.content_type not in ALLOWED_TYPES:
        raise HTTPException(415, "Upload a PNG, JPEG, or WebP image.")
    payload = await file.read()
    if not payload or len(payload) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, f"Image must be between 1 byte and {MAX_UPLOAD_BYTES // 1024 // 1024} MB.")
    image_id = uuid.uuid4().hex
    suffix = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}[file.content_type]
    destination = UPLOADS / f"{image_id}{suffix}"
    destination.write_bytes(payload)
    if cv2.imread(str(destination)) is None:
        destination.unlink(missing_ok=True)
        raise HTTPException(422, "The uploaded file is not a readable image.")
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

@app.get("/api/files/{filename}", include_in_schema=False)
def files(filename: str):
    path = RESULTS / Path(filename).name
    if not path.is_file(): raise HTTPException(404, "Result image not found.")
    return FileResponse(path)

@app.post("/api/analyze", response_model=AnalysisResponse)
async def analyze(document: UploadFile = File(...), selfie: UploadFile | None = File(None)):
    original_path = await save_image(document)
    image_id = uuid.uuid4().hex
    image = cv2.imread(str(original_path))
    processed = preprocess(image)
    processed_path = RESULTS / f"{image_id}_processed.jpg"
    cv2.imwrite(str(processed_path), processed)
    ocr = extract_fields(str(processed_path))
    validation = validate(ocr)
    tampering, overlay = analyze_tampering(processed)
    heatmap_path = RESULTS / f"{image_id}_heatmap.jpg"
    cv2.imwrite(str(heatmap_path), overlay)
    from backend.services.deepfake_service import analyze_deepfake
    deepfake = analyze_deepfake(processed)
    face_match = None
    if selfie:
        selfie_path = await save_image(selfie)
        selfie_img = cv2.imread(str(selfie_path))
        from backend.services.identity_v2_service import verify_identity
        face_match = verify_identity(image, selfie_img)
        # Deepfake analyze the selfie if it exists (usually we care about selfie liveness)
        # but let's check both or just selfie. Let's use selfie since it's the biometric check.
        deepfake = analyze_deepfake(selfie_img)
        
    risk_assessment = assess_risk(
        tampering=tampering,
        identity=face_match,
        deepfake=deepfake,
        validation=validation,
    )
    result = AnalysisResponse(
        id=image_id,
        mode=runtime_mode(),
        screening_risk=risk_assessment["risk_level"],
        risk_score=risk_assessment["risk_score"],
        reasons=risk_assessment["reasons"],
        ocr=ocr,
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
    (RESULTS / f"{image_id}.json").write_text(result.model_dump_json(indent=2), encoding="utf-8")
    try:
        audit_store.record_run(_audit_metadata(image_id, result, risk_assessment))
    except Exception:
        logger.exception("Audit metadata could not be recorded for result %s", image_id)
    return result


@app.get("/api/audit/runs", response_model=AuditRunsResponse)
def audit_runs(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    try:
        return audit_store.list_runs(limit=limit, offset=offset)
    except Exception:
        logger.exception("Audit index could not be read")
        raise HTTPException(503, "Audit index is unavailable.") from None

@app.get("/api/upload/{filename}", include_in_schema=False)
def upload_file(filename: str):
    path = UPLOADS / Path(filename).name
    if not path.is_file(): raise HTTPException(404, "Upload not found.")
    return FileResponse(path)

@app.post("/api/ocr")
async def ocr(document: UploadFile = File(...)):
    return extract_fields(str(await save_image(document)))

@app.post("/api/tampering")
async def tampering(document: UploadFile = File(...)):
    path = await save_image(document); data, _ = analyze_tampering(cv2.imread(str(path))); return data

@app.post("/api/deepfake")
async def deepfake(document: UploadFile = File(...)):
    path = await save_image(document)
    from backend.services.deepfake_service import analyze_deepfake
    return analyze_deepfake(cv2.imread(str(path)))

@app.post("/api/face-match")
async def face_match(document: UploadFile = File(...), selfie: UploadFile = File(...)):
    doc_path = await save_image(document)
    selfie_path = await save_image(selfie)
    doc_img = cv2.imread(str(doc_path))
    selfie_img = cv2.imread(str(selfie_path))
    from backend.services.identity_v2_service import verify_identity
    return verify_identity(doc_img, selfie_img)

@app.post("/api/v2/verify-identity")
async def verify_identity_v2_endpoint(document: UploadFile = File(...), selfie: UploadFile = File(...)):
    doc_path = await save_image(document)
    selfie_path = await save_image(selfie)
    doc_img = cv2.imread(str(doc_path))
    selfie_img = cv2.imread(str(selfie_path))
    from backend.services.identity_v2_service import verify_identity
    return verify_identity(doc_img, selfie_img)

@app.get("/api/result/{result_id}", response_model=AnalysisResponse)
def get_result(result_id: str):
    path = RESULTS / f"{Path(result_id).name}.json"
    if not path.is_file(): raise HTTPException(404, "Analysis result not found.")
    return json.loads(path.read_text(encoding="utf-8"))

@app.post("/api/train/evaluate")
def evaluate():
    return {"status": "baseline only", "message": "Run scripts/evaluate.py after generating data and training model weights. No metrics are fabricated by this API."}
