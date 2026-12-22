"""
Identity Impersonation Detection V2 - Backend Service.

Provides InsightFace Buffalo_L face detection, 512-D ArcFace normalized embedding extraction,
513-feature contract construction, and inference using the final 100-identity V2 model.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

import cv2
import joblib
import numpy as np

try:
    from insightface.app import FaceAnalysis
except ImportError:  # Optional AI dependency; see requirements-ai.txt
    FaceAnalysis = None

from backend.core import config
from backend.core.errors import ErrorCode, log_failure, public_message
from backend.services.explanation_service import explain_identity

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
FINAL_MODEL_PATH = ROOT / "models" / "identity_impersonation_model_v2_final_100_v2.joblib"

_model_lock = threading.Lock()
_app_instance: FaceAnalysis | None = None
_model_package: dict[str, Any] | None = None


def get_face_analyzer() -> FaceAnalysis:
    if FaceAnalysis is None:
        raise ImportError(
            "insightface is not installed; install requirements-ai.txt for face analysis"
        )
    global _app_instance
    if _app_instance is None:
        with _model_lock:
            if _app_instance is None:
                app = FaceAnalysis(name="buffalo_l", providers=["CPUExecutionProvider"])
                app.prepare(ctx_id=0, det_size=(640, 640))
                _app_instance = app
    return _app_instance


def get_v2_model_package() -> dict[str, Any]:
    global _model_package
    if _model_package is None:
        with _model_lock:
            if _model_package is None:
                if not FINAL_MODEL_PATH.is_file():
                    raise FileNotFoundError(f"Final V2 model not found: {FINAL_MODEL_PATH}")
                pkg = joblib.load(FINAL_MODEL_PATH)
                if pkg.get("feature_dimension") != 513:
                    raise ValueError(f"Invalid model feature dimension: {pkg.get('feature_dimension')}")
                _model_package = pkg
    return _model_package


def _face_geometry(face: Any) -> dict[str, Any]:
    """Return bbox, width, height and min-side size for a detected face."""
    bbox_raw = getattr(face, "bbox", None)
    if bbox_raw is None:
        return {"bbox": None, "face_width": 0.0, "face_height": 0.0, "face_size_px": 0.0}
    try:
        x1, y1, x2, y2 = [float(value) for value in bbox_raw[:4]]
    except (TypeError, ValueError, IndexError):
        return {"bbox": None, "face_width": 0.0, "face_height": 0.0, "face_size_px": 0.0}
    width = max(0.0, x2 - x1)
    height = max(0.0, y2 - y1)
    return {
        "bbox": [round(x1, 2), round(y1, 2), round(x2, 2), round(y2, 2)],
        "face_width": round(width, 2),
        "face_height": round(height, 2),
        "face_size_px": round(min(width, height), 2),
    }


def _extract_face(app: FaceAnalysis, image: np.ndarray) -> dict[str, Any]:
    empty_geometry = {"bbox": None, "face_width": 0.0, "face_height": 0.0, "face_size_px": 0.0}
    if image is None or image.size == 0:
        return {
            "valid": False,
            "face_count": 0,
            "det_score": 0.0,
            "embedding": None,
            "reason": "invalid or empty image",
            **empty_geometry,
        }

    faces = app.get(image)
    if len(faces) == 0:
        return {
            "valid": False,
            "face_count": 0,
            "det_score": 0.0,
            "embedding": None,
            "reason": "no face detected",
            **empty_geometry,
        }
    if len(faces) > 1:
        return {
            "valid": False,
            "face_count": len(faces),
            "det_score": 0.0,
            "embedding": None,
            "reason": f"multiple faces detected ({len(faces)})",
            **empty_geometry,
        }

    face = faces[0]
    geometry = _face_geometry(face)
    raw_emb = np.asarray(face.embedding, dtype=np.float32)
    norm = float(np.linalg.norm(raw_emb))
    if raw_emb.size != 512 or not np.isfinite(raw_emb).all() or norm == 0:
        return {
            "valid": False,
            "face_count": 1,
            "det_score": float(getattr(face, "det_score", 0.0)),
            "embedding": None,
            "reason": "invalid 512-D embedding",
            **geometry,
        }

    normed_emb = (raw_emb / norm).astype(np.float32)
    det_score = float(getattr(face, "det_score", 1.0))
    return {
        "valid": True,
        "face_count": 1,
        "det_score": det_score,
        "embedding": normed_emb,
        "reason": "single valid face detected",
        **geometry,
    }


def _face_quality_entry(
    data: dict[str, Any],
    min_detection_score: float,
    min_face_size_px: float,
) -> dict[str, Any]:
    det_score = float(data.get("det_score") or 0.0)
    size_px = float(data.get("face_size_px") or 0.0)
    failures: list[str] = []
    if det_score < min_detection_score:
        failures.append("detection_score_below_minimum")
    if size_px < min_face_size_px:
        failures.append("face_size_below_minimum")
    return {
        "detection_score": round(det_score, 6),
        "bbox": data.get("bbox"),
        "width": data.get("face_width"),
        "height": data.get("face_height"),
        "size_px": round(size_px, 2),
        "passed": not failures,
        "failures": failures,
    }


def verify_identity(document_image: np.ndarray, selfie_image: np.ndarray) -> dict[str, Any]:
    """
    Verify identity between an identity document portrait and a presented selfie image.
    
    Returns structured explainable result without exposing raw embeddings.
    """
    try:
        pkg = get_v2_model_package()
        app = get_face_analyzer()
    except Exception:
        log_failure(logger, ErrorCode.IDENTITY_MODEL_UNAVAILABLE,
                    "Verification model could not be loaded")
        return {
            "status": "MODEL_UNAVAILABLE",
            "decision": "UNKNOWN",
            "prediction": "MODEL UNAVAILABLE",
            "impersonation_probability": None,
            "match_probability": None,
            "classification_threshold": None,
            "cosine_similarity": None,
            "document_face_detected": False,
            "document_face_count": 0,
            "document_detection_score": None,
            "selfie_face_detected": False,
            "selfie_face_count": 0,
            "selfie_detection_score": None,
            "reference_face_detected": False,
            "reference_face_count": 0,
            "reference_detection_score": None,
            "presented_face_detected": False,
            "presented_face_count": 0,
            "presented_detection_score": None,
            "embedding_dimension": None,
            "model_version": None,
            "error_code": ErrorCode.IDENTITY_MODEL_UNAVAILABLE.value,
            "note": public_message(ErrorCode.IDENTITY_MODEL_UNAVAILABLE),
        }

    doc_data = _extract_face(app, document_image)
    selfie_data = _extract_face(app, selfie_image)

    if not doc_data["valid"] or not selfie_data["valid"]:
        reasons = []
        if not doc_data["valid"]:
            if doc_data["face_count"] == 0:
                reasons.append("Document image: no face portrait detected in document")
            else:
                reasons.append(f"Document image: {doc_data['reason']}")
        if not selfie_data["valid"]:
            if selfie_data["face_count"] == 0:
                reasons.append("Reference selfie: no human face detected")
            else:
                reasons.append(f"Reference selfie: {selfie_data['reason']}")

        if doc_data["face_count"] == 0 or selfie_data["face_count"] == 0:
            status = "NO_FACE_DETECTED"
            pred = "NO FACE DETECTED"
        elif doc_data["face_count"] > 1 or selfie_data["face_count"] > 1:
            status = "MULTIPLE_FACES_DETECTED"
            pred = "MULTIPLE FACES DETECTED"
        else:
            status = "FACE_VERIFICATION_ERROR"
            pred = "INVALID IMAGE"

        explanation = explain_identity(
            decision="UNKNOWN",
            impersonation_probability=None,
            cosine_similarity=None,
            threshold=float(pkg["classification_threshold"]),
            reference_face_count=doc_data["face_count"],
            presented_face_count=selfie_data["face_count"],
        )

        return {
            "status": status,
            "decision": "UNKNOWN",
            "prediction": pred,
            "face_detected": False,
            "impersonation_probability": None,
            "match_probability": None,
            "classification_threshold": float(pkg["classification_threshold"]),
            "cosine_similarity": None,
            "document_face_detected": doc_data["face_count"] == 1,
            "document_face_count": doc_data["face_count"],
            "document_detection_score": doc_data["det_score"] if doc_data["valid"] else None,
            "selfie_face_detected": selfie_data["face_count"] == 1,
            "selfie_face_count": selfie_data["face_count"],
            "selfie_detection_score": selfie_data["det_score"] if selfie_data["valid"] else None,
            "reference_face_detected": doc_data["face_count"] == 1,
            "reference_face_count": doc_data["face_count"],
            "reference_detection_score": doc_data["det_score"] if doc_data["valid"] else None,
            "presented_face_detected": selfie_data["face_count"] == 1,
            "presented_face_count": selfie_data["face_count"],
            "presented_detection_score": selfie_data["det_score"] if selfie_data["valid"] else None,
            "embedding_dimension": 512,
            "model_version": pkg.get("model_version", "V2_FINAL_100_V2"),
            "risk_contribution": 0,
            "explanation": explanation,
            "note": "; ".join(reasons),
        }

    min_detection_score = float(config.IDENTITY_MIN_DETECTION_SCORE)
    min_face_size_px = float(config.IDENTITY_MIN_FACE_SIZE_PX)
    doc_quality = _face_quality_entry(doc_data, min_detection_score, min_face_size_px)
    selfie_quality = _face_quality_entry(selfie_data, min_detection_score, min_face_size_px)
    quality = {
        "thresholds": {
            "min_detection_score": min_detection_score,
            "min_face_size_px": min_face_size_px,
            "face_size_rule": "min(bbox_width, bbox_height)",
        },
        "document": doc_quality,
        "selfie": selfie_quality,
        "passed": doc_quality["passed"] and selfie_quality["passed"],
    }

    if not quality["passed"]:
        issues: list[str] = []
        if not doc_quality["passed"]:
            issues.append(f"document face: {', '.join(doc_quality['failures'])}")
        if not selfie_quality["passed"]:
            issues.append(f"reference selfie face: {', '.join(selfie_quality['failures'])}")
        explanation = explain_identity(
            decision="LOW_QUALITY_FACE",
            impersonation_probability=None,
            cosine_similarity=None,
            threshold=float(pkg["classification_threshold"]),
            reference_face_count=1,
            presented_face_count=1,
            face_quality_issues=issues,
        )
        return {
            "status": "LOW_QUALITY_FACE",
            "decision": "UNKNOWN",
            "prediction": "LOW QUALITY FACE",
            "face_detected": True,
            "impersonation_probability": None,
            "match_probability": None,
            "classification_threshold": float(pkg["classification_threshold"]),
            "cosine_similarity": None,
            "document_face_detected": True,
            "document_face_count": 1,
            "document_detection_score": round(doc_data["det_score"], 6),
            "selfie_face_detected": True,
            "selfie_face_count": 1,
            "selfie_detection_score": round(selfie_data["det_score"], 6),
            "reference_face_detected": True,
            "reference_face_count": 1,
            "reference_detection_score": round(doc_data["det_score"], 6),
            "presented_face_detected": True,
            "presented_face_count": 1,
            "presented_detection_score": round(selfie_data["det_score"], 6),
            "embedding_dimension": 512,
            "model_version": pkg.get("model_version", "V2_FINAL_100_V2"),
            "risk_contribution": 0,
            "explanation": explanation,
            "note": (
                "Face quality is below the configured threshold for identity matching; "
                "manual review or a better image is required. " + "; ".join(issues)
            ),
            "quality": quality,
        }

    # Valid single face in both images -> compute features and predict
    doc_emb = doc_data["embedding"]
    selfie_emb = selfie_data["embedding"]

    abs_diff = np.abs(doc_emb - selfie_emb)
    cos_sim = float(np.dot(doc_emb, selfie_emb))
    features = np.concatenate([abs_diff, [cos_sim]]).astype(np.float32).reshape(1, -1)

    model = pkg["model"]
    prob = float(model.predict_proba(features)[0, 1])
    threshold = float(pkg["classification_threshold"])

    is_impersonation = prob >= threshold
    decision = "IMPERSONATION" if is_impersonation else "MATCH"
    prediction = "MISMATCH" if is_impersonation else "MATCH"
    risk_contribution = 40 if is_impersonation else 0

    explanation = explain_identity(
        decision=decision,
        impersonation_probability=prob,
        cosine_similarity=cos_sim,
        threshold=threshold,
        reference_face_count=1,
        presented_face_count=1,
    )

    return {
        "status": "SUCCESS",
        "decision": decision,
        "prediction": prediction,
        "face_detected": True,
        "impersonation_probability": round(prob, 6),
        "match_probability": round(1.0 - prob, 6),
        "classification_threshold": round(threshold, 6),
        "cosine_similarity": round(cos_sim, 6),
        "document_face_detected": True,
        "document_face_count": 1,
        "document_detection_score": round(doc_data["det_score"], 6),
        "selfie_face_detected": True,
        "selfie_face_count": 1,
        "selfie_detection_score": round(selfie_data["det_score"], 6),
        "reference_face_detected": True,
        "reference_face_count": 1,
        "reference_detection_score": round(doc_data["det_score"], 6),
        "presented_face_detected": True,
        "presented_face_count": 1,
        "presented_detection_score": round(selfie_data["det_score"], 6),
        "embedding_dimension": 512,
        "model_version": pkg.get("model_version", "V2_FINAL_100_V2"),
        "risk_contribution": risk_contribution,
        "explanation": explanation,
        "note": f"Verification decision: {decision} (impersonation probability: {prob:.4f}, threshold: {threshold:.4f}, cosine similarity: {cos_sim:.4f})",
    }
