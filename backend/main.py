from __future__ import annotations
import json
import logging
import shutil
import uuid
from pathlib import Path
import cv2
from fastapi import FastAPI, File, HTTPException, UploadFile
from PIL import Image, UnidentifiedImageError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.requests import Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from backend.core.config import (
    FRONTEND,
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

logger = logging.getLogger(__name__)
from backend.schemas.results import AnalysisResponse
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
            "engines": engine_availability()}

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


async def save_image(file: UploadFile) -> Path:
    if file.content_type not in ALLOWED_TYPES:
        raise HTTPException(415, "Upload a PNG, JPEG, or WebP image.")
    image_id = uuid.uuid4().hex
    suffix = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}[file.content_type]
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
        if not IMAGE_MAGIC[file.content_type](bytes(head)):
            raise HTTPException(415, "File content does not match the declared image type.")
        _validate_image_file(destination)
        if cv2.imread(str(destination)) is None:
            raise HTTPException(422, "The uploaded file is not a readable image.")
    except HTTPException:
        destination.unlink(missing_ok=True)
        raise
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return destination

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
    return result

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
