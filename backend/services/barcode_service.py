"""Bounded, local barcode screening; never an authenticity verdict."""
import re
import time

import cv2

MAX_ATTEMPTS = 8
TIME_BUDGET = 2.0
MAX_SIDE = 1600


def optional_reader():
    try:
        import zxingcpp
        return zxingcpp
    except (ImportError, OSError):
        return None


def normalize(value):
    return re.sub(r"[^A-Z0-9]", "", str(value).upper())


def screen_barcode(image, ocr):
    reader = optional_reader()
    result = dict(detected=False, symbology=None, raw_value=None,
                  matches_ocr_id=None, status="not_detected",
                  optional_decoder_available=reader is not None)
    deadline = time.monotonic() + TIME_BUDGET
    unreadable = False
    failed = False
    try:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
        h, w = gray.shape
        scale = min(1.0, MAX_SIDE / max(h, w))
        if scale < 1:
            gray = cv2.resize(gray, (max(1, int(w * scale)), max(1, int(h * scale))))
        detector = cv2.QRCodeDetector()
        for attempt in range(MAX_ATTEMPTS):
            if time.monotonic() >= deadline:
                break
            variant = gray
            if attempt >= 4:
                factor = min(2.0, MAX_SIDE / max(gray.shape))
                variant = cv2.resize(gray, None, fx=factor, fy=factor)
            rotation = attempt % 4
            if rotation:
                variant = cv2.rotate(variant, (cv2.ROTATE_90_CLOCKWISE,
                    cv2.ROTATE_180, cv2.ROTATE_90_COUNTERCLOCKWISE)[rotation - 1])
            payload, symbology = "", None
            try:
                payload, points, _ = detector.detectAndDecode(variant)
                unreadable |= points is not None
                if payload:
                    symbology = "QR"
            except cv2.error:
                failed = True
            if not payload and reader is not None and time.monotonic() < deadline:
                try:
                    codes = reader.read_barcodes(variant, formats=(
                        reader.BarcodeFormat.PDF417 | reader.BarcodeFormat.Code128))
                    if codes:
                        payload = codes[0].text
                        symbology = str(codes[0].format)
                        unreadable |= not bool(payload)
                except Exception:
                    failed = True
            if payload:
                ident = (ocr.get("fields", {}).get("id_number") or {}).get("value")
                left, right = normalize(payload), normalize(ident or "")
                match = left == right if left and right else None
                return dict(result, detected=True, symbology=symbology,
                            raw_value=payload, matches_ocr_id=match,
                            status="match" if match is True else
                            "mismatch" if match is False else "not_comparable")
    except (cv2.error, AttributeError, ValueError, TypeError):
        failed = True
    if unreadable:
        result.update(detected=True, status="unreadable")
    elif failed or time.monotonic() >= deadline:
        result["status"] = "unavailable"
    elif reader is None:
        result["status"] = "not_detected"
        result["optional_decoder_status"] = "unavailable"
    return result
