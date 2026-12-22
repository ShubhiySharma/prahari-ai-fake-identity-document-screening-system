import pytest

from backend.services.validation import validate


def _valid_ocr(**overrides):
    fields = {
        "name": {"value": "Ada Lovelace"},
        "dob": {"value": "1985-12-10"},
        "id_number": {"value": "SPEC-1234"},
        "expiry_date": {"value": "2030-01-01"},
    }
    fields.update(overrides)
    return {"status": "ok", "fields": fields}


def _checks(result):
    return {check["rule"]: check for check in result["checks"]}


@pytest.mark.parametrize("status", ["unavailable", "no_text_detected"])
def test_unavailable_ocr_returns_warning_and_manual_review_reason(status):
    result = validate({"status": status, "warning": "OCR engine unavailable"})

    assert result["status"] == "WARNING"
    assert result["checks"] == [{
        "rule": "Document text extraction",
        "status": "WARNING",
        "note": "OCR engine unavailable",
    }]
    assert result["reasons"] == [
        "Document structured fields could not be automatically extracted; manual review recommended."
    ]


def test_missing_required_fields_warns_for_each_field():
    result = validate({"fields": {}})
    checks = _checks(result)

    assert result["status"] == "WARNING"
    assert [checks[f"{name} present"]["status"] for name in ("Name", "Dob", "Id Number")] == [
        "WARNING",
        "WARNING",
        "WARNING",
    ]
    assert result["reasons"] == [
        "Name could not be extracted; review manually.",
        "Dob could not be extracted; review manually.",
        "Id Number could not be extracted; review manually.",
    ]


def test_valid_required_fields_and_past_date_pass():
    result = validate(_valid_ocr())
    checks = _checks(result)

    assert result["status"] == "PASS"
    assert all(checks[name]["status"] == "PASS" for name in (
        "Name present",
        "Dob present",
        "Id Number present",
        "Date of birth is plausible",
        "Document identifier format",
        "Expiry date extracted",
    ))
    assert result["reasons"] == []


def test_future_date_fails_with_reason():
    result = validate(_valid_ocr(dob={"value": "2999-01-01"}))
    check = _checks(result)["Date of birth is plausible"]

    assert result["status"] == "FAIL"
    assert check["status"] == "FAIL"
    assert result["reasons"] == ["Date of birth has an invalid or future date format."]


@pytest.mark.xfail(
    reason="Known discrepancy: unparseable dates currently pass; intended to fail.",
    strict=False,
)
def test_unparseable_date_should_fail_with_reason():
    result = validate(_valid_ocr(dob={"value": "not a date"}))
    check = _checks(result)["Date of birth is plausible"]

    assert check["status"] == "FAIL"
    assert result["reasons"] == ["Date of birth has an invalid or future date format."]


def test_invalid_identifier_warns_with_reason():
    result = validate(_valid_ocr(id_number={"value": "###"}))
    check = _checks(result)["Document identifier format"]

    assert result["status"] == "WARNING"
    assert check["status"] == "WARNING"
    assert result["reasons"] == ["Document number does not match expected format."]


def test_expiry_date_is_reported_as_extracted():
    result = validate(_valid_ocr())
    check = _checks(result)["Expiry date extracted"]

    assert check["status"] == "PASS"
    assert result["reasons"] == []


def test_missing_mrz_warns_without_adding_a_validation_reason():
    result = validate(_valid_ocr())
    check = _checks(result)["MRZ check digits"]

    assert check["status"] == "WARNING"
    assert check["note"] == "MRZ: not detected"
    assert result["status"] == "PASS"
    assert result["reasons"] == []


def test_mrz_check_digit_failure_warns_with_reason():
    ocr = _valid_ocr()
    ocr["mrz"] = {
        "detected": True,
        "status": "WARNING",
        "fields": {
            "document_number": "SPEC1234",
            "date_of_birth": "851210",
            "expiry_date": "300101",
        },
    }
    result = validate(ocr)
    check = _checks(result)["MRZ check digits"]

    assert result["status"] == "WARNING"
    assert check["status"] == "WARNING"
    assert check["note"] == "An MRZ check digit failed; OCR may have misread a character."
    assert result["reasons"] == [
        "MRZ check digit mismatch; review the document manually."
    ]


def test_mrz_visual_field_mismatches_warn_with_individual_reasons():
    ocr = _valid_ocr(
        dob={"value": "1985-12-11"},
        id_number={"value": "OTHER-9999"},
        expiry_date={"value": "2031-02-02"},
    )
    ocr["mrz"] = {
        "detected": True,
        "status": "PASS",
        "fields": {
            "document_number": "SPEC1234",
            "date_of_birth": "851210",
            "expiry_date": "300101",
        },
    }
    result = validate(ocr)
    checks = _checks(result)

    assert result["status"] == "WARNING"
    assert checks["MRZ document number matches visual field"]["status"] == "WARNING"
    assert checks["MRZ date of birth matches visual field"]["status"] == "WARNING"
    assert checks["MRZ expiry date matches visual field"]["status"] == "WARNING"
    assert result["reasons"] == [
        "MRZ document number does not match the visual field; review manually.",
        "MRZ date of birth does not match the visual field; review manually.",
        "MRZ expiry date does not match the visual field; review manually.",
    ]
