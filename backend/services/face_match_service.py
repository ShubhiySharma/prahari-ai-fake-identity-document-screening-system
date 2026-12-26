"""Consented 1:1 face comparison with lightweight OpenCV models (YuNet + SFace).

The models are small CPU ONNX files from the OpenCV Model Zoo:
- YuNet face detection (~230 KB)
- SFace face recognition (~37 MB)

They are downloaded on first use and cached on disk. Nothing is sent to an
external service. A similarity score is not proof of identity; the result is a
screening cue that always requires human review.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import urllib.request
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from backend.core import config
from backend.core.errors import ErrorCode, log_failure, public_message

logger = logging.getLogger(__name__)

MODEL_SOURCES = {
    "yunet": (
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
        "face_detection_yunet_2023mar.onnx",
        "yunet.onnx",
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    ),
    "sface": (
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/"
        "face_recognition_sface_2021dec.onnx",
        "sface.onnx",
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
    ),
}

MODEL_VERSION = "YuNet 2023mar + SFace 2021dec (OpenCV)"
_engine_lock = threading.Lock()
_recognizer: Any = None
_models_ready = False


class FaceModelUnavailable(RuntimeError):
    """Raised when the local face models cannot be used."""


def _model_dir() -> Path:
    return Path(config.FACE_MODEL_DIR)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download(url: str, destination: Path) -> None:
    if not config.FACE_MODEL_DOWNLOAD:
        raise FaceModelUnavailable("Face model download is disabled.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "Prahari/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response, temporary.open("wb") as out:
            while True:
                chunk = response.read(1024 * 256)
                if not chunk:
                    break
                out.write(chunk)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def _ensure_model(kind: str) -> Path:
    url, name, expected = MODEL_SOURCES[kind]
    path = _model_dir() / name
    if path.is_file():
        if _sha256(path) == expected:
            return path
        # A corrupt or partial cache file is replaced.
        path.unlink(missing_ok=True)
    _download(url, path)
    if _sha256(path) != expected:
        path.unlink(missing_ok=True)
        raise FaceModelUnavailable(f"Checksum mismatch for face model {kind}.")
    return path


def ensure_models() -> tuple[Path, Path]:
    global _models_ready
    if _models_ready:
        return _model_dir() / "yunet.onnx", _model_dir() / "sface.onnx"
    with _engine_lock:
        if not _models_ready:
            yunet = _ensure_model("yunet")
            sface = _ensure_model("sface")
            _models_ready = True
            return yunet, sface
    return _model_dir() / "yunet.onnx", _model_dir() / "sface.onnx"


def models_cached() -> bool:
    """True when both model files exist and match their expected checksums."""
    for _key, (_url, name, expected) in MODEL_SOURCES.items():
        path = _model_dir() / name
        if not path.is_file() or _sha256(path) != expected:
            return False
    return True


def face_engine_available() -> bool:
    """Cheap check used by /api/health. Never downloads or loads a model."""
    try:
        return hasattr(cv2, "FaceDetectorYN") and hasattr(cv2, "FaceRecognizerSF")
    except Exception:
        return False


def _get_recognizer():
    global _recognizer
    if _recognizer is None:
        _yunet_path, sface_path = ensure_models()
        _recognizer = cv2.FaceRecognizerSF.create(str(sface_path), "")
    return _recognizer


def detect_faces(image: np.ndarray) -> list[dict[str, Any]]:
    """Return detected faces with bounding boxes and detection scores."""
    if image is None or getattr(image, "size", 0) == 0:
        return []
    yunet_path, _sface = ensure_models()
    height, width = image.shape[:2]
    detector = cv2.FaceDetectorYN.create(
        str(yunet_path), "", (width, height), 0.6, 0.3, 5000
    )
    detector.setInputSize((width, height))
    _ok, faces = detector.detect(image)
    if faces is None:
        return []
    results = []
    for face in faces:
        values = np.asarray(face, dtype=np.float32).ravel()
        if values.size < 15:
            continue
        x, y, w, h = [float(v) for v in values[:4]]
        results.append(
            {
                "bbox": [round(x, 2), round(y, 2), round(x + w, 2), round(y + h, 2)],
                "width": round(w, 2),
                "height": round(h, 2),
                "score": round(float(values[14]), 4),
                "raw": values,
            }
        )
    results.sort(key=lambda item: item["width"] * item["height"], reverse=True)
    return results


def _extract_face(image: np.ndarray, label: str, allow_dominant: bool = False) -> dict[str, Any]:
    faces = detect_faces(image)
    if len(faces) == 0:
        return {
            "valid": False,
            "face_count": 0,
            "det_score": 0.0,
            "embedding": None,
            "reason": "no face detected",
            "label": label,
        }
    selected_index = 0
    secondary_ignored = 0
    if len(faces) > 1:
        # Many identity documents show a large primary portrait and a much
        # smaller "ghost" portrait. Use the largest face for 1:1 comparison
        # only when it clearly dominates the other detected faces.
        largest_area = faces[0]["width"] * faces[0]["height"]
        second_area = faces[1]["width"] * faces[1]["height"]
        if allow_dominant and largest_area >= 4 * max(1.0, second_area):
            selected_index = 0
            secondary_ignored = len(faces) - 1
        else:
            return {
                "valid": False,
                "face_count": len(faces),
                "det_score": 0.0,
                "embedding": None,
                "reason": f"multiple faces detected ({len(faces)})",
                "label": label,
            }
    face = faces[selected_index]
    recognizer = _get_recognizer()
    try:
        aligned = recognizer.alignCrop(image, face["raw"])
        feature = recognizer.feature(aligned)
    except Exception:
        log_failure(logger, ErrorCode.IDENTITY_MODEL_UNAVAILABLE, "Face feature could not be computed")
        raise FaceModelUnavailable("Face feature could not be computed.") from None
    embedding = np.asarray(feature, dtype=np.float32).ravel()
    norm = float(np.linalg.norm(embedding))
    if embedding.size == 0 or not np.isfinite(embedding).all() or norm == 0:
        raise FaceModelUnavailable("Invalid face feature vector.")
    return {
        "valid": True,
        "face_count": len(faces),
        "secondary_faces_ignored": secondary_ignored,
        "det_score": face["score"],
        "embedding": embedding / norm,
        "reason": (
            f"primary portrait selected; {secondary_ignored} smaller face(s) ignored"
            if secondary_ignored
            else "single valid face detected"
        ),
        "bbox": face["bbox"],
        "face_width": face["width"],
        "face_height": face["height"],
        "face_size_px": min(face["width"], face["height"]),
        "label": label,
    }


def _unavailable_result(note: str | None = None) -> dict[str, Any]:
    return {
        "status": "MODEL_UNAVAILABLE",
        "decision": "UNKNOWN",
        "prediction": "MODEL UNAVAILABLE",
        "face_detected": False,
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
        "embedding_dimension": 128,
        "model_version": MODEL_VERSION,
        "error_code": ErrorCode.IDENTITY_MODEL_UNAVAILABLE.value,
        "note": note or public_message(ErrorCode.IDENTITY_MODEL_UNAVAILABLE),
    }


def _face_counts_result(
    document: np.ndarray,
    selfie: np.ndarray,
    doc_data: dict[str, Any],
    selfie_data: dict[str, Any],
    threshold: float,
) -> dict[str, Any]:
    doc_count = int(doc_data["face_count"])
    selfie_count = int(selfie_data["face_count"])
    if doc_count == 0 or selfie_count == 0:
        status = "NO_FACE_DETECTED"
        prediction = "NO FACE DETECTED"
    else:
        status = "MULTIPLE_FACES_DETECTED"
        prediction = "MULTIPLE FACES DETECTED"
    reasons = []
    if doc_count == 0:
        reasons.append("document image: no face portrait detected")
    elif doc_count > 1:
        reasons.append(f"document image: {doc_count} faces detected (exactly one is required)")
    if selfie_count == 0:
        reasons.append("reference image: no face detected")
    elif selfie_count > 1:
        reasons.append(f"reference image: {selfie_count} faces detected (exactly one is required)")
    return {
        "status": status,
        "decision": "UNKNOWN",
        "prediction": prediction,
        "face_detected": doc_count == 1 and selfie_count == 1,
        "impersonation_probability": None,
        "match_probability": None,
        "classification_threshold": round(threshold, 4),
        "cosine_similarity": None,
        "document_face_detected": doc_count == 1,
        "document_face_count": doc_count,
        "document_detection_score": round(doc_data.get("det_score") or 0.0, 4),
        "selfie_face_detected": selfie_count == 1,
        "selfie_face_count": selfie_count,
        "selfie_detection_score": round(selfie_data.get("det_score") or 0.0, 4),
        "reference_face_detected": doc_count == 1,
        "reference_face_count": doc_count,
        "reference_detection_score": round(doc_data.get("det_score") or 0.0, 4),
        "presented_face_detected": selfie_count == 1,
        "presented_face_count": selfie_count,
        "presented_detection_score": round(selfie_data.get("det_score") or 0.0, 4),
        "embedding_dimension": 128,
        "model_version": MODEL_VERSION,
        "engine": "opencv_sface",
        "note": "; ".join(reasons),
        "explanation": (
            "Face comparison could not run because both images must contain exactly one detectable face. "
            + "; ".join(reasons)
            + ". This is not a match or a mismatch."
        ),
    }


def verify_identity_opencv(document_image: np.ndarray, selfie_image: np.ndarray) -> dict[str, Any]:
    """Compare one face in a document image with one face in a reference image."""
    if not face_engine_available():
        return _unavailable_result("This OpenCV build has no face recognition support.")
    threshold = float(config.FACE_MATCH_COSINE_THRESHOLD)
    try:
        doc_data = _extract_face(document_image, "document", allow_dominant=True)
        selfie_data = _extract_face(selfie_image, "reference")
    except FaceModelUnavailable:
        return _unavailable_result()
    except Exception:
        log_failure(logger, ErrorCode.IDENTITY_MODEL_UNAVAILABLE, "Face comparison could not run")
        return _unavailable_result()

    if not doc_data["valid"] or not selfie_data["valid"]:
        return _face_counts_result(document_image, selfie_image, doc_data, selfie_data, threshold)

    cosine = float(np.dot(doc_data["embedding"], selfie_data["embedding"]))
    cosine = max(-1.0, min(1.0, cosine))
    is_match = cosine >= threshold
    decision = "MATCH" if is_match else "IMPERSONATION"
    prediction = "MATCH" if is_match else "MISMATCH"
    explanation = (
        f"Face similarity score is {cosine:.3f} (cosine similarity) against a screening "
        f"threshold of {threshold:.3f}. The faces are {'consistent' if is_match else 'not consistent'} "
        "with each other. This is a similarity cue from YuNet and SFace, not proof of identity, "
        "and it requires trained human review."
    )
    return {
        "status": "SUCCESS",
        "decision": decision,
        "prediction": prediction,
        "face_detected": True,
        "impersonation_probability": None,
        "match_probability": None,
        "classification_threshold": round(threshold, 4),
        "cosine_similarity": round(cosine, 4),
        "document_face_detected": True,
        "document_face_count": int(doc_data.get("face_count") or 1),
        "document_secondary_faces_ignored": int(doc_data.get("secondary_faces_ignored") or 0),
        "document_detection_score": round(doc_data["det_score"], 4),
        "selfie_face_detected": True,
        "selfie_face_count": 1,
        "selfie_detection_score": round(selfie_data["det_score"], 4),
        "reference_face_detected": True,
        "reference_face_count": 1,
        "reference_detection_score": round(doc_data["det_score"], 4),
        "presented_face_detected": True,
        "presented_face_count": 1,
        "presented_detection_score": round(selfie_data["det_score"], 4),
        "embedding_dimension": 128,
        "model_version": MODEL_VERSION,
        "engine": "opencv_sface",
        "risk_contribution": 0 if is_match else 40,
        "explanation": explanation,
        "note": (
            f"Similarity comparison: {prediction} (cosine similarity {cosine:.3f}, "
            f"threshold {threshold:.3f}). Similarity is not proof of identity."
            + (
                f" The document shows {doc_data['face_count']} faces; the largest "
                "primary portrait was used and smaller secondary portrait(s) were ignored."
                if doc_data.get("secondary_faces_ignored")
                else ""
            )
        ),
    }


def verify_faces(document_image: np.ndarray, selfie_image: np.ndarray) -> dict[str, Any]:
    """Use the trained V2 pipeline when present, else the OpenCV YuNet + SFace path."""
    v2_result: dict[str, Any] | None = None
    try:
        from backend.services.identity_v2_service import FINAL_MODEL_PATH, verify_identity as v2_verify

        if not FINAL_MODEL_PATH.is_file():
            raise FileNotFoundError("V2 model is not installed")
        v2_result = v2_verify(document_image, selfie_image)
        if isinstance(v2_result, dict) and v2_result.get("status") != "MODEL_UNAVAILABLE":
            return v2_result
    except Exception:
        v2_result = None

    opencv_result = verify_identity_opencv(document_image, selfie_image)
    if opencv_result.get("status") != "MODEL_UNAVAILABLE":
        return opencv_result
    if isinstance(v2_result, dict):
        return v2_result
    return opencv_result
