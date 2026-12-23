from backend.services.risk import assess_risk, score


def test_failure_increases_score():
    value, level, _ = score(
        {"checks": [{"status": "FAIL"}], "reasons": ["Invalid field"]},
        {"tamper_probability_estimate": 0},
        {"face_count": 0},
    )
    assert value >= 47 and level in {"MEDIUM", "HIGH"}


def test_tampered_mismatch_is_high():
    result = assess_risk(
        tampering={"prediction": "TAMPERED", "tamper_probability": 0.91},
        identity={"prediction": "MISMATCH", "match_probability": 0.04},
        deepfake={"prediction": "REAL-LIKE"},
    )
    assert result["risk_level"] == "HIGH"
    assert result["signals"]["tampering"] == "TAMPERED"
    assert result["signals"]["identity"] == "MISMATCH"
    assert result["requires_manual_review"] is True
    assert result["signals"]["tamper_probability"] == 0.91
    assert result["signals"]["deepfake"] == "CLEAR"


def test_tampered_match_is_elevated():
    result = assess_risk(
        tampering={"prediction": "TAMPERED", "tamper_probability": 0.55},
        identity={"prediction": "MATCH", "match_probability": 0.88},
        deepfake={"prediction": "CLEAR"},
    )
    assert result["risk_level"] in {"MEDIUM", "HIGH"}
    assert result["risk_level"] != "LOW"
    assert result["requires_manual_review"] is True
    assert result["signals"]["deepfake"] == "CLEAR"


def test_real_mismatch_is_high():
    result = assess_risk(
        tampering={"prediction": "REAL", "tamper_probability": 0.12},
        identity={"prediction": "MISMATCH"},
        deepfake={"prediction": "NO FACE DETECTED"},
    )
    assert result["risk_level"] == "HIGH"
    assert result["signals"]["deepfake"] == "NOT_CHECKED"


def test_real_match_is_low():
    result = assess_risk(
        tampering={"prediction": "REAL", "tamper_probability": 0.08},
        identity={"prediction": "MATCH", "match_probability": 0.97},
        deepfake={"prediction": "REAL-LIKE"},
    )
    assert result["risk_level"] == "LOW"
    assert result["requires_manual_review"] is False
    assert result["signals"]["deepfake"] == "CLEAR"


def test_tampering_unavailable_is_unknown_not_real():
    result = assess_risk(
        tampering={"prediction": "MODEL UNAVAILABLE", "tamper_probability": None},
        identity={"prediction": "MATCH"},
        deepfake={"prediction": "CLEAR"},
    )
    assert result["risk_level"] == "UNKNOWN"
    assert result["signals"]["tampering"] == "MODEL_UNAVAILABLE"
    assert result["requires_manual_review"] is True
    assert result["signals"]["tamper_probability"] is None
    assert result["signals"]["deepfake"] == "CLEAR"


def test_identity_unavailable_not_treated_as_match():
    result = assess_risk(
        tampering={"prediction": "REAL"},
        identity={"prediction": "MODEL_UNAVAILABLE"},
        deepfake={"face_count": 0},
    )
    assert result["signals"]["identity"] == "MODEL_UNAVAILABLE"
    assert result["risk_level"] == "UNKNOWN"
    assert result["requires_manual_review"] is True
    assert result["signals"]["deepfake"] == "NOT_CHECKED"


def test_missing_identity_is_not_checked():
    result = assess_risk(
        tampering={"prediction": "REAL"},
        identity=None,
        deepfake={"face_count": 0},
    )
    assert result["signals"]["identity"] == "NOT_CHECKED"
    assert result["risk_level"] == "LOW"
    assert result["signals"]["deepfake"] == "NOT_CHECKED"


def test_low_risk_with_unavailable_signal_requires_review_without_passed_claim():
    result = assess_risk(
        tampering={"prediction": "REAL", "tamper_probability": 0.08},
        identity={"prediction": "MATCH", "match_probability": 0.97},
        deepfake={"prediction": "MODEL UNAVAILABLE"},
    )
    assert result["risk_level"] == "LOW"
    assert result["requires_manual_review"] is True
    assert "manual review" in result["recommended_action"].lower()
    assert "Verification Passed" not in result["recommended_action"]


def test_does_not_fabricate_probabilities():
    result = assess_risk(
        tampering={"prediction": "TAMPERED"},
        identity={"prediction": "MISMATCH"},
        deepfake={"prediction": "MODEL UNAVAILABLE"},
    )
    assert result["signals"]["tamper_probability"] is None
    assert result["signals"]["match_probability"] is None
    assert result["signals"]["deepfake_manipulation_probability"] is None
    assert result["signals"]["deepfake"] == "MODEL_UNAVAILABLE"
