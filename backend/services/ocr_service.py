from __future__ import annotations
import logging
import re
import threading
from typing import Any
import numpy as np
import cv2

from backend.core.errors import ErrorCode, log_failure, public_message
from backend.services.mrz_service import parse_mrz

logger = logging.getLogger(__name__)

_reader_instance = None
_reader_lock = threading.Lock()


def get_ocr_reader():
    global _reader_instance
    if _reader_instance is None:
        with _reader_lock:
            if _reader_instance is None:
                import easyocr
                _reader_instance = easyocr.Reader(["en"], gpu=False, verbose=False)
    return _reader_instance


def extract_fields(image_path: str) -> dict[str, Any]:
    """Extract text and structured identity fields using EasyOCR."""
    try:
        reader = get_ocr_reader()
        raw_results = reader.readtext(image_path)
    except Exception:
        log_failure(logger, ErrorCode.OCR_ENGINE_UNAVAILABLE,
                    "OCR engine could not process image")
        return {
            "status": "unavailable",
            "error_code": ErrorCode.OCR_ENGINE_UNAVAILABLE.value,
            "warning": public_message(ErrorCode.OCR_ENGINE_UNAVAILABLE),
            "fields": {},
            "boxes": [],
            "raw_text": "",
            "mrz": parse_mrz(""),
        }

    if not raw_results:
        return {
            "status": "no_text_detected",
            "warning": "No readable text detected in the document image.",
            "fields": {},
            "boxes": [],
            "raw_text": "",
            "mrz": parse_mrz(""),
        }

    lines = []
    boxes = []
    for bbox, text, conf in raw_results:
        clean_text = str(text).strip()
        if clean_text:
            lines.append(clean_text)
            boxes.append({
                "text": clean_text,
                "confidence": round(float(conf), 4),
                "box": [[int(pt[0]), int(pt[1])] for pt in bbox],
            })

    joined = "\n".join(lines)
    one_line = " ".join(lines)

    patterns = {
        "name": [
            r"(?:NAME|GIVEN\s+NAME|FULL\s+NAME)\s*[:\-]?\s*([A-Za-z][A-Za-z\s.]{1,28}[A-Za-z])(?=\n|$|\s{2,})",
            r"(?:NAME)\s*[:\-]?\s*([A-Za-z .]{2,25})",
        ],
        "dob": [
            r"(?:DATE\s+OF\s+BIRTH|DOB|BIRTH\s+DATE)\s*[:\-]?\s*(\d{4}[-/.]\d{1,2}[-/.]\d{1,2})",
            r"(?:DATE\s+OF\s+BIRTH|DOB|BIRTH\s+DATE)\s*[:\-]?\s*(\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4})",
        ],
        "id_number": [
            r"(?:DOCUMENT\s+ID|DOC\s+ID|ID\s+NO|ID\s+NUMBER|ID\s*#)\s*[:\-]?\s*([A-Z0-9X-]{4,20})",
            r"\b(SPEC-\d{4}-\d{3,4})\b",
            r"\bID:\s*([A-Z0-9X-]{4,20})\b",
        ],
        "expiry_date": [
            r"(?:EXPIRY\s+DATE|EXP\s+DATE|EXPIRY)\s*[:\-]?\s*(\d{4}[-/.]\d{1,2}[-/.]\d{1,2})",
            r"(?:EXPIRY\s+DATE|EXP\s+DATE|EXPIRY)\s*[:\-]?\s*(\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4})",
        ],
        "nationality": [
            r"(?:NATIONALITY|NAT)\s*[:\-]?\s*([A-Za-z]{3,20})",
        ],
    }

    fields: dict[str, Any] = {}
    for key, pattern_list in patterns.items():
        for pat in pattern_list:
            found = re.search(pat, joined, re.I) or re.search(pat, one_line, re.I)
            if found:
                val = found.group(1).strip() if found.groups() else found.group(0).strip()
                # Find matching confidence from boxes; never invent a fallback score.
                matched_conf: float | None = None
                for b in boxes:
                    if val.lower() in b["text"].lower():
                        raw_conf = b.get("confidence")
                        if raw_conf is not None:
                            matched_conf = round(float(raw_conf), 2)
                        break
                fields[key] = {
                    "value": val,
                    "confidence": matched_conf,
                }
                break

    return {
        "status": "ok",
        "warning": None,
        "fields": fields,
        "boxes": boxes,
        "raw_text": joined[:1500],
        "mrz": parse_mrz(joined),
    }