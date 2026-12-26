from __future__ import annotations
import logging
import re
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from backend.core.errors import ErrorCode, log_failure, public_message
from backend.services.deepfake_model import predict

logger = logging.getLogger(__name__)

BLOCK_SIZE = 32
MAX_REGIONS = 5

_EDITING_SOFTWARE = re.compile(
    r"(photoshop|gimp|canva|pixlr|affinity|lightroom|snapseed|illustrator|inkscape|"
    r"paint\.net|photopea|krita|img2go|fotojet|remove\.bg)",
    re.I,
)
_EXIF_SOFTWARE = 0x0131
_EXIF_MAKE = 0x010F
_EXIF_MODEL = 0x0110
_EXIF_DATETIME = 0x0132
_EXIF_DATETIME_ORIGINAL = 0x9003


def _clean_text(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="ignore")
    text = str(value).replace("\x00", "").strip()
    return text[:120] or None


def analyze_metadata(image_path: str | Path) -> dict:
    """Inspect image metadata for editing-software and timestamp inconsistencies.

    Metadata is easy to strip and easy to fake. Findings are weak screening
    cues, never proof of manipulation.
    """
    result = {
        "available": False,
        "format": None,
        "has_exif": False,
        "software": None,
        "camera": None,
        "created": None,
        "modified": None,
        "flags": [],
        "note": "Metadata could not be read. A missing metadata block is common after messaging apps and re-saving.",
    }
    try:
        with Image.open(image_path) as image:
            result["available"] = True
            result["format"] = image.format
            info = dict(image.info or {})
            exif = {}
            try:
                exif = dict(image.getexif() or {})
            except Exception:
                exif = {}
            software = _clean_text(exif.get(_EXIF_SOFTWARE) or info.get("Software"))
            make = _clean_text(exif.get(_EXIF_MAKE))
            model = _clean_text(exif.get(_EXIF_MODEL))
            created = _clean_text(exif.get(_EXIF_DATETIME_ORIGINAL))
            modified = _clean_text(exif.get(_EXIF_DATETIME))
            result["has_exif"] = bool(exif)
            result["software"] = software
            result["camera"] = " ".join(part for part in (make, model) if part) or None
            result["created"] = created
            result["modified"] = modified
            flags = []
            if software and _EDITING_SOFTWARE.search(software):
                flags.append("editing_software_tag")
            if created and modified and modified < created:
                flags.append("modified_before_created")
            result["flags"] = flags
            if flags:
                result["note"] = (
                    "Metadata flags were found. Editing software or timestamp inconsistencies "
                    "are weak screening cues: ordinary graphics tools and clocks can cause them, "
                    "and metadata can be removed or forged."
                )
            elif result["has_exif"]:
                result["note"] = "Metadata is present and has no listed inconsistency. It does not prove the image is unedited."
            else:
                result["note"] = "No EXIF metadata is present. This is common after re-saving and is not itself a warning."
    except Exception:
        logger.debug("Image metadata could not be read")
    return result


def localize_regions(energy: np.ndarray) -> list[dict]:
    """Rank connected blocks by excess mean absolute JPEG error."""
    height, width = energy.shape
    ys = np.arange(0, height, BLOCK_SIZE)
    xs = np.arange(0, width, BLOCK_SIZE)
    areas = np.minimum(BLOCK_SIZE, height - ys)[:, None] * np.minimum(BLOCK_SIZE, width - xs)[None, :]
    sums = np.add.reduceat(np.add.reduceat(energy.astype(np.float64), ys, axis=0), xs, axis=1)
    scores = sums / areas
    median = float(np.median(scores))
    mad = float(np.median(np.abs(scores - median)))
    threshold = median + max(3.0, 4.0 * 1.4826 * mad)
    mask = (scores > threshold).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    peaks = np.zeros(count, dtype=np.float64)
    np.maximum.at(peaks, labels.ravel(), scores.ravel())
    regions = []
    for idx in range(1, count):
        bx, by, bw, bh, _ = map(int, stats[idx])
        x, y = bx * BLOCK_SIZE, by * BLOCK_SIZE
        strength = round(min(1.0, float(peaks[idx] - median) / 18.0), 4)
        regions.append({
            "label": "Compression-inconsistency signal",
            "x": x, "y": y,
            "width": min(width, (bx + bw) * BLOCK_SIZE) - x,
            "height": min(height, (by + bh) * BLOCK_SIZE) - y,
            "strength": strength,
        })
    regions.sort(key=lambda region: (-region["strength"], region["y"], region["x"]))
    regions = regions[:MAX_REGIONS]
    for rank, region in enumerate(regions, 1):
        region["rank"] = rank
    return regions


def detect_tone_anomalies(image: np.ndarray) -> list[dict]:
    """Find large flat rectangles with a slightly different paper tone.

    A common document edit is a pasted or painted patch whose background tone
    is close to, but not exactly, the page background. The check is narrow by
    design: it only looks at large, mostly rectangular, low-variation regions
    that sit inside the page and differ slightly from the dominant border tone.
    It is a screening cue, not proof of tampering.
    """
    if image is None or image.ndim != 3 or image.size == 0:
        return []
    height, width = image.shape[:2]
    if height < 80 or width < 80:
        return []
    # Work on a bounded copy so large images stay fast on a CPU-only host.
    scale = min(1.0, 960.0 / float(max(height, width)))
    if scale < 1.0:
        small = cv2.resize(image, (int(width * scale), int(height * scale)), interpolation=cv2.INTER_AREA)
    else:
        small = image
    sh, sw = small.shape[:2]
    ring_width = max(6, int(round(12 * min(1.0, scale + 0.4))))
    ring = np.concatenate(
        [
            small[:ring_width].reshape(-1, 3),
            small[-ring_width:].reshape(-1, 3),
            small[:, :ring_width].reshape(-1, 3),
            small[:, -ring_width:].reshape(-1, 3),
        ]
    )
    quantized_ring = (ring // 8) * 8 + 4
    ring_values, ring_counts = np.unique(quantized_ring, axis=0, return_counts=True)
    background = ring_values[ring_counts.argmax()].astype(np.float32)

    quantized = ((small // 16) * 16 + 8).reshape(-1, 3)
    values, counts = np.unique(quantized, axis=0, return_counts=True)
    order = np.argsort(-counts)[:12]
    anomalies: list[dict] = []
    seen: list[tuple[int, int, int, int]] = []
    image_float = small.astype(np.float32)
    min_area = max(800, int(4000 * scale * scale))
    min_w = max(20, int(40 * scale))
    min_h = max(8, int(12 * scale))
    for index in order:
        if int(counts[index]) < min_area:
            continue
        color = values[index].astype(np.float32)
        delta = float(np.linalg.norm(color - background))
        if not 3.0 <= delta <= 35.0:
            continue
        mask = (np.linalg.norm(image_float - color, axis=2) < 6).astype(np.uint8)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=4)
        for component in range(1, count):
            x, y, box_w, box_h, area = [int(v) for v in stats[component]]
            if area < min_area or box_w < min_w or box_h < min_h:
                continue
            if x <= ring_width or y <= ring_width or x + box_w >= sw - ring_width or y + box_h >= sh - ring_width:
                continue
            fill = area / float(box_w * box_h)
            if fill < 0.5:
                continue
            box_key = (x, y, box_w, box_h)
            if any(
                abs(x - sx) <= 4 and abs(y - sy) <= 4 and abs(box_w - ssx) <= 4 and abs(box_h - ssy) <= 4
                for sx, sy, ssx, ssy in seen
            ):
                continue
            seen.append(box_key)
            strength = round(min(1.0, max(0.2, fill * min(1.0, delta / 15.0))), 4)
            full_x = int(round(x / scale))
            full_y = int(round(y / scale))
            full_w = min(width - full_x, int(round(box_w / scale)))
            full_h = min(height - full_y, int(round(box_h / scale)))
            anomalies.append(
                {
                    "label": "Background tone anomaly",
                    "x": full_x,
                    "y": full_y,
                    "width": full_w,
                    "height": full_h,
                    "strength": strength,
                    "tone_difference": round(delta, 1),
                }
            )
    anomalies.sort(key=lambda region: (-region["strength"], region["y"], region["x"]))
    return anomalies[:MAX_REGIONS]


def analyze_tampering(image: np.ndarray) -> tuple[dict, np.ndarray]:
    """ELA-style compression signal plus tone-anomaly cue, labelled heuristic."""
    ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 88])
    recompressed = cv2.imdecode(encoded, cv2.IMREAD_COLOR) if ok else image
    if recompressed is None:
        recompressed = image
    diff = cv2.absdiff(image, recompressed)
    energy = cv2.cvtColor(diff, cv2.COLOR_BGR2GRAY)
    normalized = cv2.normalize(energy, None, 0, 255, cv2.NORM_MINMAX)
    heat = cv2.applyColorMap(normalized, cv2.COLORMAP_JET)
    overlay = cv2.addWeighted(image, .62, heat, .38, 0)
    estimate = round(min(0.85, float(np.mean(energy)) / 18), 2)
    ela_regions = localize_regions(energy)
    tone_regions = detect_tone_anomalies(image)
    regions = (ela_regions + tone_regions)[:MAX_REGIONS]
    regions.sort(key=lambda region: (-region["strength"], region["y"], region["x"]))
    for rank, region in enumerate(regions, 1):
        region["rank"] = rank
    prediction = "TAMPERED" if (estimate >= 0.35 or tone_regions) else "REAL"
    for region in regions:
        x, y = region["x"], region["y"]
        end = (x + region["width"] - 1, y + region["height"] - 1)
        cv2.rectangle(overlay, (x, y), end, (255, 255, 255), 2)
        cv2.putText(overlay, str(region["rank"]), (x, min(image.shape[0] - 1, y + 15)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
    return {
        "status": "CHECKED",
        "prediction": prediction,
        "mode": "DEMO HEURISTIC",
        "signal_type": "document_image_tampering",
        "tamper_probability_estimate": estimate,
        "tamper_probability": estimate,
        "suspicious_regions": regions,
        "indicators": {
            "ela_mean_error": estimate,
            "ela_regions": len(ela_regions),
            "tone_anomalies": len(tone_regions),
        },
        "metadata": None,
        "confidence_label": "HEURISTIC",
        "limitations": "ELA-style compression cues and background-tone patch cues are heuristics. Resaving, screenshots, filters and scan noise can create similar cues, uniform edits can be missed, and a flagged patch is not proof of manipulation. This is not a trained tampering model.",
        "note": "Compression differences and tone anomalies are screening cues, not proof of manipulation. Resaving, screenshots and scan noise can produce similar cues."
    }, overlay

def analyze_face(image: np.ndarray) -> dict:
    if not hasattr(cv2, "CascadeClassifier") or not hasattr(cv2, "data"):
        return {"mode": "DEMO HEURISTIC", "prediction": "FACE DETECTOR UNAVAILABLE", "manipulation_probability_estimate": None, "face_count": 0, "note": "The installed OpenCV build does not include the optional Haar face detector. No deepfake conclusion was made."}
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5)
    if len(faces) == 0:
        return {"mode": "DEMO HEURISTIC", "prediction": "NO FACE DETECTED", "manipulation_probability_estimate": None, "face_count": 0, "note": "No face region was available for deepfake-model analysis."}
    x, y, w, h = max(faces, key=lambda face: face[2] * face[3])
    pad = int(max(w, h) * .15)
    crop = image[max(0, y-pad):min(image.shape[0], y+h+pad), max(0, x-pad):min(image.shape[1], x+w+pad)]
    try:
        result = predict(crop)
        result.update({"face_count": int(len(faces)), "face_box": {"x": int(x), "y": int(y), "width": int(w), "height": int(h)}})
        return result
    except Exception:
        log_failure(logger, ErrorCode.FORENSICS_MODEL_UNAVAILABLE,
                    "Deepfake checkpoint could not be loaded")
        return {"mode": "DEMO HEURISTIC", "prediction": "MODEL UNAVAILABLE", "manipulation_probability_estimate": None, "face_count": int(len(faces)), "error_code": ErrorCode.FORENSICS_MODEL_UNAVAILABLE.value, "note": public_message(ErrorCode.FORENSICS_MODEL_UNAVAILABLE)}
