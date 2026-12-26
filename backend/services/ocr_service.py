from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any

import cv2
import numpy as np

from backend.core.errors import ErrorCode, log_failure, public_message
from backend.services.mrz_service import parse_mrz

logger = logging.getLogger(__name__)

_reader_instance = None
_reader_lock = threading.Lock()

ENGINE_NAME = "RapidOCR ONNX (PP-OCR)"


def get_ocr_reader():
    """Return the shared RapidOCR engine, created on first use."""
    global _reader_instance
    if _reader_instance is None:
        with _reader_lock:
            if _reader_instance is None:
                from rapidocr_onnxruntime import RapidOCR

                _reader_instance = RapidOCR()
    return _reader_instance


def _unavailable() -> dict[str, Any]:
    return {
        "status": "unavailable",
        "error_code": ErrorCode.OCR_ENGINE_UNAVAILABLE.value,
        "warning": public_message(ErrorCode.OCR_ENGINE_UNAVAILABLE),
        "fields": {},
        "boxes": [],
        "raw_text": "",
        "mrz": parse_mrz(""),
        "engine": ENGINE_NAME,
    }


def _run_engine(engine, image: np.ndarray) -> list[tuple[Any, str, float]]:
    output = engine(image)
    # rapidocr-onnxruntime returns (results, elapsed); newer releases differ.
    raw = output[0] if isinstance(output, tuple) else output
    results = []
    for item in raw or []:
        try:
            box, text, confidence = item[0], item[1], float(item[2])
        except (TypeError, ValueError, IndexError):
            continue
        clean = str(text).strip()
        if clean:
            results.append((box, clean, confidence))
    return results


def _entries(raw_results: list[tuple[Any, str, float]]) -> list[dict[str, Any]]:
    entries = []
    for box, text, confidence in raw_results:
        try:
            points = [[int(round(float(pt[0]))), int(round(float(pt[1])))] for pt in box]
        except (TypeError, ValueError, IndexError):
            points = []
        if len(points) < 4:
            continue
        xs = [pt[0] for pt in points]
        ys = [pt[1] for pt in points]
        entries.append(
            {
                "text": text,
                "confidence": round(float(confidence), 4),
                "box": points,
                "x": min(xs),
                "y": min(ys),
                "width": max(1, max(xs) - min(xs)),
                "height": max(1, max(ys) - min(ys)),
            }
        )
    return entries


def _group_rows(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group text boxes into visual lines, ordered top to bottom, left to right."""
    ordered = sorted(entries, key=lambda item: (item["y"] + item["height"] / 2, item["x"]))
    rows: list[dict[str, Any]] = []
    for entry in ordered:
        center = entry["y"] + entry["height"] / 2
        matched = None
        for row in rows:
            if abs(center - row["center"]) <= max(entry["height"], row["height"]) * 0.65:
                matched = row
                break
        if matched is None:
            rows.append(
                {
                    "center": center,
                    "height": entry["height"],
                    "entries": [entry],
                }
            )
        else:
            matched["entries"].append(entry)
    for row in rows:
        row["entries"].sort(key=lambda item: item["x"])
        row["text"] = " ".join(item["text"] for item in row["entries"])
        row["confidence"] = round(
            sum(item["confidence"] for item in row["entries"]) / len(row["entries"]), 4
        )
    rows.sort(key=lambda row: row["center"])
    return rows


def _clean_value(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip(" :;|")


# Day-month-year and year-month-day dates, including OCR forms such as
# "15 Jan 1983", "28-May 2023" and "18 02 12037". The impossible date is
# returned intact so the validation step can flag it instead of guessing.
_DATE_PATTERN = (
    r"(?:\d{1,2}[\s./-](?:[A-Za-z]{3,9}|\d{1,2})[\s./-]\d{2,5}"
    r"|\d{1,4}[\s./-]\d{1,2}[\s./-]\d{1,4})"
)


def _first_row_value(
    rows: list[dict[str, Any]],
    label_pattern: str,
    value_pattern: str,
    all_labels_pattern: str = "",
) -> tuple[str, float] | None:
    """Find a label and return its value with the confidence of its row."""
    label_re = re.compile(rf"(?<![A-Za-z]){label_pattern}\s*[:#\-]?\s*(.*)$", re.I)
    value_re = re.compile(value_pattern, re.I)
    all_labels_re = (
        re.compile(rf"(?<![A-Za-z])(?:{all_labels_pattern})", re.I)
        if all_labels_pattern
        else None
    )
    for index, row in enumerate(rows):
        match = label_re.search(row["text"])
        if not match:
            continue
        candidate = _clean_value(match.group(1))
        # "NOM / Surname" can yield the other label word as the candidate.
        # Reject a candidate that is only a known field label and look on.
        if candidate and all_labels_re and all_labels_re.search(candidate):
            candidate = ""
        if candidate and value_re.search(candidate):
            # Keep the leading value if trailing labels are joined on the row.
            value_match = value_re.search(candidate)
            return _clean_value(value_match.group(0)), row["confidence"]
        # Label box alone on its row: the value is either to its right on the
        # same visual line (already joined) or on a following line. Real cards
        # often place a local-language line between the label and the Latin
        # value, so look a little further, but stop before another field label.
        for offset in range(1, 3):
            if index + offset >= len(rows):
                break
            next_row = rows[index + offset]
            if all_labels_re and all_labels_re.search(next_row["text"]):
                break
            value_match = value_re.search(next_row["text"])
            if value_match and not label_re.search(next_row["text"]):
                return _clean_value(value_match.group(0)), next_row["confidence"]
    return None


def _extract_fields(rows: list[dict[str, Any]]) -> dict[str, Any]:
    patterns: dict[str, tuple[str, str]] = {
        "name": (
            r"(?:FULL\s*NAME|GIVEN\s*NAMES?|SURNAME|FAMILY\s*NAME|NOM|NAME)",
            r"[A-Za-z][A-Za-z.\-' ]{1,38}[A-Za-z.]",
        ),
        "dob": (
            r"(?:DATE\s*OF\s*BIRTH|BIRTH\s*DATE|DATE\s*DE\s*NAISS\.?|DOB)",
            _DATE_PATTERN,
        ),
        "gender": (
            r"(?:GENDER|SEXE?|SEX)",
            r"(?:\b(?:MALE|FEMALE|OTHER|NON[- ]?BINARY)\b|(?-i:\b[MF]\b))",
        ),
        "id_number": (
            r"(?:DOCUMENT\s*(?:ID|NUMBER|NO\.?)|DOC\s*ID|ID\s*CARD\s*(?:NUMBER|NO\.?)|ID\s*NUMBER|ID\s*NO\.?|ID\s*#|IDENTIFICATION\s*NUMBER|N[°O]\s*DU\s*DOCUMENT)",
            r"(?-i:(?=[A-Z0-9X\-]*\d)[A-Z0-9][A-Z0-9X\-]{3,22})",
        ),
        "nationality": (
            r"(?:NATIONALITY|NATIONALITE|NAT\.?)",
            r"[A-Za-z][A-Za-z ]{2,24}",
        ),
        "expiry_date": (
            r"(?:DATE\s*OF\s*EXPIRY|EXPIRY\s*DATE|DATE\s*D['’]?\s*EXPIR\w*\.?|EXPIRY|EXP\.?\s*DATE)",
            _DATE_PATTERN,
        ),
    }
    all_labels_pattern = "|".join(label for label, _value in patterns.values())
    stopwords = {
        "specimen",
        "identity",
        "republic",
        "demo",
        "valid",
        "not",
        "land",
        "number",
        "dob",
        "gender",
        "nationality",
        "name",
    }
    fields: dict[str, Any] = {}
    for key, (label_pattern, value_pattern) in patterns.items():
        found = _first_row_value(rows, label_pattern, value_pattern, all_labels_pattern)
        if not found:
            continue
        value, confidence = found
        value = _clean_value(value)
        if not value:
            continue
        # Trim a trailing label if two fields were joined onto one line.
        value = re.split(
            r"\s+(?:DOB|DATE\s+OF\s+BIRTH|GENDER|ID\s+NUMBER|DOCUMENT\s+ID|NATIONALITY|EXPIRY)\b",
            value,
            maxsplit=1,
            flags=re.I,
        )[0].strip()
        if not value:
            continue
        if key == "name":
            words = [word.strip(".").lower() for word in value.split() if word.strip(".")]
            if any(word in stopwords for word in words):
                continue
            if not (1 <= len(words) <= 5):
                continue
        if key == "nationality" and value.strip().lower() in stopwords:
            continue
        fields[key] = {
            "value": value,
            "confidence": round(min(1.0, max(0.0, float(confidence))), 2),
        }
    return fields


def _parse_entries(entries: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any], str]:
    rows = _group_rows(entries)
    joined = "\n".join(row["text"] for row in rows)
    fields = _extract_fields(rows)
    return fields, {"rows": rows}, joined


def _box_angle(entry: dict[str, Any]) -> float:
    """Angle of the text baseline in image coordinates (degrees)."""
    points = entry.get("box") or []
    if len(points) < 2:
        return 0.0
    dx = float(points[1][0] - points[0][0])
    dy = float(points[1][1] - points[0][1])
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return 0.0
    import math

    return math.degrees(math.atan2(dy, dx))


def _skew_degrees(entries: list[dict[str, Any]]) -> float:
    """Median text baseline angle, snapped to 0, 90, 180 or -90."""
    angles = [_box_angle(entry) for entry in entries]
    if not angles:
        return 0.0
    # Fold each angle so near-horizontal and near-vertical directions cluster.
    horizontal = sum(1 for angle in angles if abs(angle) <= 30 or abs(angle) >= 150)
    vertical_up = sum(1 for angle in angles if 60 <= angle <= 120)
    vertical_down = sum(1 for angle in angles if -120 <= angle <= -60)
    if horizontal >= vertical_up and horizontal >= vertical_down:
        return 0.0
    return 90.0 if vertical_up >= vertical_down else -90.0


def _rotate_image(image: np.ndarray, degrees: int) -> np.ndarray:
    code = {
        90: cv2.ROTATE_90_COUNTERCLOCKWISE,
        180: cv2.ROTATE_180,
        270: cv2.ROTATE_90_CLOCKWISE,
        -90: cv2.ROTATE_90_CLOCKWISE,
        -270: cv2.ROTATE_90_COUNTERCLOCKWISE,
    }.get(degrees)
    if code is None:
        return image
    return cv2.rotate(image, code)


def _enhance_gray(image: np.ndarray) -> np.ndarray:
    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8)).apply(l)
    return cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)


def _field_score(fields: dict[str, Any]) -> int:
    return sum(1 for key in ("name", "dob", "id_number") if key in fields)


def extract_fields(image_path: str) -> dict[str, Any]:
    """Extract text and structured identity fields with a lightweight ONNX OCR."""
    started = time.time()
    image = cv2.imread(str(image_path))
    if image is None or image.size == 0:
        try:
            get_ocr_reader()
        except Exception:
            log_failure(
                logger,
                ErrorCode.OCR_ENGINE_UNAVAILABLE,
                "OCR engine could not process image",
            )
        return _unavailable()

    try:
        engine = get_ocr_reader()
        raw_results = _run_engine(engine, image)
    except Exception:
        log_failure(
            logger,
            ErrorCode.OCR_ENGINE_UNAVAILABLE,
            "OCR engine could not process image",
        )
        return _unavailable()

    orientation = 0
    enhanced = False

    # Poor lighting: retry once on a contrast-enhanced copy when little is read.
    if not raw_results or sum(len(text) for _, text, _ in raw_results) < 12:
        try:
            enhanced_results = _run_engine(engine, _enhance_gray(image))
        except Exception:
            enhanced_results = []
        if len(enhanced_results) > len(raw_results):
            raw_results = enhanced_results
            enhanced = True

    entries = _entries(raw_results)

    # Rotated document: measure the text baseline angle and re-run upright.
    skew = _skew_degrees(entries) if entries else 0.0
    if skew:
        # The baseline points up/down when the page is sideways. Rotate the
        # page the opposite way so the text runs left to right.
        correction = int(skew)
        rotated = _rotate_image(image, correction)
        try:
            rotated_raw = _run_engine(engine, rotated)
        except Exception:
            rotated_raw = []
        rotated_entries = _entries(rotated_raw)
        if rotated_entries and _field_score(_parse_entries(rotated_entries)[0]) >= _field_score(
            _parse_entries(entries)[0]
        ):
            image = rotated
            entries = rotated_entries
            orientation = correction % 360

    fields: dict[str, Any] = {}
    rows_info: dict[str, Any] = {}
    joined = ""
    if entries:
        fields, rows_info, joined = _parse_entries(entries)

    # Still missing key fields on an unusual layout: try other orientations.
    if entries and _field_score(fields) < 2:
        best = (fields, entries, rows_info, joined, orientation)
        best_score = _field_score(fields)
        for correction in (90, 270, 180):
            rotated = _rotate_image(image, correction)
            try:
                rotated_raw = _run_engine(engine, rotated)
            except Exception:
                continue
            rotated_entries = _entries(rotated_raw)
            if not rotated_entries:
                continue
            rotated_fields, rotated_rows, rotated_joined = _parse_entries(rotated_entries)
            score = _field_score(rotated_fields)
            if score > best_score:
                best = (
                    rotated_fields,
                    rotated_entries,
                    rotated_rows,
                    rotated_joined,
                    correction,
                )
                best_score = score
            if best_score == 3:
                break
        fields, entries, rows_info, joined, orientation = best

    if not entries:
        return {
            "status": "no_text_detected",
            "warning": "No readable text detected in the document image.",
            "fields": {},
            "boxes": [],
            "raw_text": "",
            "mrz": parse_mrz(""),
            "engine": ENGINE_NAME,
            "processing_time_ms": int((time.time() - started) * 1000),
        }

    boxes = [
        {
            "text": entry["text"],
            "confidence": entry["confidence"],
            "box": entry["box"],
        }
        for entry in entries
    ]
    confidences = [entry["confidence"] for entry in entries]
    average_confidence = round(sum(confidences) / len(confidences), 4) if confidences else None

    return {
        "status": "ok",
        "warning": None,
        "fields": fields,
        "boxes": boxes,
        "raw_text": joined[:1500],
        "mrz": parse_mrz(joined),
        "engine": ENGINE_NAME,
        "average_confidence": average_confidence,
        "line_count": len(rows_info.get("rows", [])),
        "orientation_degrees": orientation,
        "low_light_enhanced": enhanced,
        "processing_time_ms": int((time.time() - started) * 1000),
    }
