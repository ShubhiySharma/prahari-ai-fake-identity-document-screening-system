from __future__ import annotations
from datetime import datetime
import re


def _normalise_date_text(value: str) -> str:
    clean = value.strip().replace(".", "-").replace("/", "-")
    clean = re.sub(r"\s+", "-", clean)
    return re.sub(r"-+", "-", clean)


def _parse_date(date_str: str) -> bool:
    clean = _normalise_date_text(date_str)
    formats = ["%Y-%m-%d", "%d-%m-%Y", "%m-%d-%Y", "%Y-%m", "%d-%b-%Y", "%d-%B-%Y"]
    for fmt in formats:
        try:
            parsed = datetime.strptime(clean, fmt)
            return parsed <= datetime.now()
        except ValueError:
            continue
    return False  # An unreadable date must be reviewed, not silently accepted.


def _mrz_date(value: str) -> str | None:
    """Convert a visual date to MRZ YYMMDD form when it parses."""
    clean = _normalise_date_text(value)
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%m-%d-%Y", "%d-%b-%Y", "%d-%B-%Y"):
        try:
            return datetime.strptime(clean, fmt).strftime("%y%m%d")
        except ValueError:
            continue
    return None


def _same_identifier(left: str, right: str) -> bool:
    return re.sub(r"[^A-Z0-9]", "", left.upper()) == re.sub(
        r"[^A-Z0-9]", "", right.upper()
    )


def _mrz_checks(ocr: dict, fields: dict) -> tuple[list[dict], list[str]]:
    """Cross-check a parsed MRZ against the visual OCR fields."""
    mrz = ocr.get("mrz") or {}
    if not mrz.get("detected"):
        return (
            [{"rule": "MRZ check digits", "status": "WARNING",
              "note": "MRZ: not detected"}],
            [],
        )
    checks = [{
        "rule": "MRZ check digits",
        "status": "PASS" if mrz.get("status") == "PASS" else "WARNING",
        "note": "All MRZ check digits match."
        if mrz.get("status") == "PASS"
        else "An MRZ check digit failed; OCR may have misread a character.",
    }]
    reasons = []
    if mrz.get("status") != "PASS":
        reasons.append("MRZ check digit mismatch; review the document manually.")
    mrz_fields = mrz.get("fields", {})
    comparisons = (
        ("document number", "id_number", "document_number", _same_identifier),
        ("date of birth", "dob", "date_of_birth", None),
        ("expiry date", "expiry_date", "expiry_date", None),
    )
    for label, visual_key, mrz_key, compare in comparisons:
        visual = fields.get(visual_key, {}).get("value")
        parsed = mrz_fields.get(mrz_key)
        if not visual or not parsed:
            continue
        matched = (
            compare(str(visual), str(parsed))
            if compare
            else _mrz_date(str(visual)) == parsed
        )
        checks.append({
            "rule": f"MRZ {label} matches visual field",
            "status": "PASS" if matched else "WARNING",
        })
        if not matched:
            reasons.append(
                f"MRZ {label} does not match the visual field; review manually."
            )
    return checks, reasons


def validate(ocr: dict) -> dict:
    fields = ocr.get("fields", {})
    ocr_status = ocr.get("status", "ok")
    checks, reasons = [], []
    
    if ocr_status in {"unavailable", "no_text_detected"}:
        checks.append({
            "rule": "Document text extraction",
            "status": "WARNING",
            "note": ocr.get("warning", "No structured OCR fields could be extracted."),
        })
        reasons.append("Document structured fields could not be automatically extracted; manual review recommended.")
        return {"status": "WARNING", "checks": checks, "reasons": reasons}

    required = ("name", "dob", "id_number")
    for key in required:
        passed = key in fields
        rule_name = f"{key.replace('_', ' ').title()} present"
        checks.append({
            "rule": rule_name,
            "status": "PASS" if passed else "WARNING"
        })
        if not passed:
            reasons.append(f"{key.replace('_', ' ').title()} could not be extracted; review manually.")

    dob = fields.get("dob", {}).get("value")
    if dob:
        valid_dob = _parse_date(dob)
        checks.append({"rule": "Date of birth is plausible", "status": "PASS" if valid_dob else "FAIL"})
        if not valid_dob:
            reasons.append("Date of birth has an invalid or future date format.")

    ident = fields.get("id_number", {}).get("value", "")
    if ident:
        valid_id = bool(re.search(r"[A-Z0-9-]{4,}", ident.upper()))
        checks.append({"rule": "Document identifier format", "status": "PASS" if valid_id else "WARNING"})
        if not valid_id:
            reasons.append("Document number does not match expected format.")

    expiry = fields.get("expiry_date", {}).get("value")
    if expiry:
        checks.append({"rule": "Expiry date extracted", "status": "PASS"})

    average_conf = ocr.get("average_confidence")
    if isinstance(average_conf, (int, float)):
        if average_conf < 0.60:
            checks.append({
                "rule": "OCR text confidence",
                "status": "WARNING",
                "note": f"Low mean OCR token confidence ({average_conf:.2f}). Verify every field manually.",
            })
            reasons.append("OCR text confidence is low; verify extracted fields against the original document.")
        else:
            checks.append({
                "rule": "OCR text confidence",
                "status": "PASS",
                "note": f"Mean OCR token confidence {average_conf:.2f}.",
            })

    mrz_checks, mrz_reasons = _mrz_checks(ocr, fields)
    checks.extend(mrz_checks)
    reasons.extend(mrz_reasons)

    failures = sum(c["status"] == "FAIL" for c in checks)
    status = "FAIL" if failures else ("WARNING" if reasons else "PASS")
    return {"status": status, "checks": checks, "reasons": reasons}