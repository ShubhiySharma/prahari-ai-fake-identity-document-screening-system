"""Engineering screening score for document + identity signals.

This module does **not** estimate a probability of fraud. The numeric
``risk_score`` is a transparent, configurable point total used to rank
cases for human review. Model softmax values are copied into ``signals``
only when a caller already provided them; missing values stay ``None``.
"""

from __future__ import annotations

from typing import Any, Mapping

from backend.services.explanation_service import (
    explain_identity,
    explain_overall_risk,
    explain_tampering,
    explain_validation,
)

# ---------------------------------------------------------------------------
# Configurable engineering weights (not calibrated probabilities)
# ---------------------------------------------------------------------------

BASE_SCORE = 5
MAX_SCORE = 100

POINTS_TAMPERED = 40
POINTS_IDENTITY_MISMATCH = 40
POINTS_DEEPFAKE_SUSPICIOUS = 20
POINTS_VALIDATION_FAIL = 42
POINTS_VALIDATION_WARNING = 5
POINTS_MULTIPLE_FACES = 15
POINTS_METADATA_FLAG = 5
MAX_METADATA_POINTS = 10

# TAMPERED + MATCH: HIGH if the classifier probability is at least this,
# otherwise MEDIUM. Used only when the caller supplied a probability.
TAMPERED_MATCH_HIGH_PROBABILITY = 0.70

SCORE_HIGH_AT = 65
SCORE_MEDIUM_AT = 30

TAMPERING_STATES = frozenset({"REAL", "TAMPERED", "MODEL_UNAVAILABLE"})
IDENTITY_STATES = frozenset({"MATCH", "MISMATCH", "NOT_CHECKED", "MODEL_UNAVAILABLE", "LOW_QUALITY_FACE"})
DEEPFAKE_STATES = frozenset({"CLEAR", "SUSPICIOUS", "NOT_CHECKED", "MODEL_UNAVAILABLE"})
RISK_LEVELS = frozenset({"LOW", "MEDIUM", "HIGH", "UNKNOWN"})

_LEVEL_RANK = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "UNKNOWN": 3}

# Phrases that mean "this adapter did not produce a usable face verdict"
_DEEPFAKE_NOT_CHECKED = frozenset(
    {
        "NO FACE DETECTED",
        "FACE DETECTOR UNAVAILABLE",
        "NOT_CHECKED",
        "NOT CHECKED",
        "INVALID IMAGE",
    }
)
_DEEPFAKE_SUSPICIOUS = frozenset(
    {
        "SUSPICIOUS",
        "MANIPULATED / SYNTHETIC",
        "MANIPULATED",
        "SYNTHETIC",
        "FAKE",
        "DEEPFAKE",
    }
)
_DEEPFAKE_CLEAR = frozenset(
    {
        "CLEAR",
        "REAL-LIKE",
        "REAL_LIKE",
        "REAL",
        "NO_EVIDENCE",
        "NO EVIDENCE",
    }
)


def _as_dict(value: Mapping[str, Any] | None) -> dict[str, Any]:
    return dict(value) if value else {}


def _clean_label(value: Any) -> str:
    return str(value or "").strip().upper().replace("-", "_")


def _optional_float(payload: Mapping[str, Any], *keys: str) -> float | None:
    """Return the first present numeric value, or None. Never default to 0."""
    for key in keys:
        if key not in payload:
            continue
        raw = payload[key]
        if raw is None:
            return None
        try:
            return float(raw)
        except (TypeError, ValueError):
            return None
    return None


def _normalize_unavailable(label: str) -> bool:
    compact = label.replace(" ", "_")
    return compact in {"MODEL_UNAVAILABLE", "UNAVAILABLE"}


def normalize_tampering(tampering: Mapping[str, Any] | None) -> str:
    """Map a forensics (or legacy) payload to REAL | TAMPERED | MODEL_UNAVAILABLE."""
    payload = _as_dict(tampering)
    prediction = _clean_label(payload.get("prediction"))

    if _normalize_unavailable(prediction) or prediction in {"MODEL UNAVAILABLE"}:
        return "MODEL_UNAVAILABLE"
    if prediction == "TAMPERED":
        return "TAMPERED"
    if prediction == "REAL":
        return "REAL"

    probability = _optional_float(
        payload,
        "tamper_probability",
        "tamper_probability_estimate",
    )
    # Legacy heuristic API only: a numeric estimate without a class label.
    if probability is not None:
        return "TAMPERED" if probability >= 0.35 else "REAL"

    if not payload:
        return "MODEL_UNAVAILABLE"
    return "MODEL_UNAVAILABLE"


def normalize_identity(identity: Mapping[str, Any] | None) -> str:
    """Map an identity payload to MATCH | MISMATCH | NOT_CHECKED | MODEL_UNAVAILABLE."""
    if identity is None:
        return "NOT_CHECKED"
    payload = _as_dict(identity)
    if not payload:
        return "NOT_CHECKED"

    candidates = [
        _clean_label(payload.get(key))
        for key in ("prediction", "decision", "status", "identity")
        if payload.get(key)
    ]
    if not candidates:
        return "MODEL_UNAVAILABLE"
    if any(label in {"LOW_QUALITY_FACE", "LOW QUALITY FACE"} for label in candidates):
        return "LOW_QUALITY_FACE"
    prediction = candidates[0]
    if prediction in {"NOT_CHECKED", "NOT CHECKED", "SKIPPED"}:
        return "NOT_CHECKED"
    if _normalize_unavailable(prediction) or prediction in {"MODEL UNAVAILABLE", "NOT AVAILABLE"}:
        return "MODEL_UNAVAILABLE"
    if prediction in {"LOW_QUALITY_FACE", "LOW QUALITY FACE"}:
        return "LOW_QUALITY_FACE"
    if prediction in {"MATCH", "GENUINE"}:
        return "MATCH"
    if prediction in {"MISMATCH", "IMPERSONATION"}:
        return "MISMATCH"
    if prediction in {"NO_FACE_DETECTED", "NO FACE DETECTED"}:
        return "NOT_CHECKED"
    return "MODEL_UNAVAILABLE"


def normalize_deepfake(deepfake: Mapping[str, Any] | None) -> str:
    """Map a face/deepfake payload to CLEAR | SUSPICIOUS | NOT_CHECKED | MODEL_UNAVAILABLE."""
    payload = _as_dict(deepfake)
    if not payload:
        return "NOT_CHECKED"

    prediction = _clean_label(payload.get("prediction"))
    if _normalize_unavailable(prediction) or prediction in {"MODEL UNAVAILABLE"}:
        return "MODEL_UNAVAILABLE"
    if prediction in _DEEPFAKE_NOT_CHECKED or prediction.replace(" ", "_") in {
        "NO_FACE_DETECTED",
        "FACE_DETECTOR_UNAVAILABLE",
        "INVALID_IMAGE",
    }:
        return "NOT_CHECKED"
    if prediction in _DEEPFAKE_SUSPICIOUS or "MANIPULATED" in prediction or "DEEPFAKE" in prediction:
        return "SUSPICIOUS"
    if prediction in _DEEPFAKE_CLEAR:
        return "CLEAR"
    # Face count with no class: nothing to score.
    if payload.get("face_count") is not None and "prediction" not in payload:
        return "NOT_CHECKED"
    if "prediction" not in payload:
        return "NOT_CHECKED"
    return "MODEL_UNAVAILABLE"


def _validation_points(validation: Mapping[str, Any] | None) -> tuple[int, list[str]]:
    payload = _as_dict(validation)
    reasons = [str(item) for item in payload.get("reasons", []) if item]
    fail_points = 0
    warn_points = 0
    for check in payload.get("checks", []) or []:
        status = str(check.get("status", "")).upper()
        if status == "FAIL":
            fail_points += POINTS_VALIDATION_FAIL
        elif status == "WARNING":
            warn_points += POINTS_VALIDATION_WARNING
    total_points = fail_points + min(warn_points, 15)
    return total_points, reasons


def _tampered_match_level(tamper_probability: float | None) -> str:
    """Elevated (not LOW) when the document is TAMPERED but identity MATCHES."""
    if tamper_probability is None:
        return "HIGH"
    if tamper_probability >= TAMPERED_MATCH_HIGH_PROBABILITY:
        return "HIGH"
    return "MEDIUM"


def _combine_levels(*levels: str) -> str:
    return max(levels, key=lambda item: _LEVEL_RANK.get(item, 0))


def _level_from_score(risk_score: int) -> str:
    if risk_score >= SCORE_HIGH_AT:
        return "HIGH"
    if risk_score >= SCORE_MEDIUM_AT:
        return "MEDIUM"
    return "LOW"


def _decision_from_signals(
    tampering: str,
    identity: str,
    deepfake: str,
    tamper_probability: float | None,
) -> tuple[str, str, bool]:
    """Return (table_level, rule_id, unavailable_is_material).

    MODEL_UNAVAILABLE is never treated as REAL, MATCH, or CLEAR.
    """
    if tampering == "MODEL_UNAVAILABLE":
        return (
            "UNKNOWN",
            "tampering_model_unavailable",
            True,
        )

    if identity == "MODEL_UNAVAILABLE":
        if tampering == "TAMPERED":
            return (
                "HIGH",
                "tampered_identity_model_unavailable",
                True,
            )
        return (
            "UNKNOWN",
            "identity_model_unavailable",
            True,
        )

    if identity == "LOW_QUALITY_FACE":
        if tampering == "TAMPERED":
            return (
                "HIGH",
                "tampered_identity_low_quality_face",
                True,
            )
        return (
            "UNKNOWN",
            "identity_low_quality_face",
            True,
        )

    if tampering == "TAMPERED" and identity == "MISMATCH":
        return "HIGH", "tampered_and_mismatch", False

    if tampering == "REAL" and identity == "MISMATCH":
        return "HIGH", "real_document_identity_mismatch", False

    if tampering == "TAMPERED" and identity == "MATCH":
        level = _tampered_match_level(tamper_probability)
        return level, "tampered_but_identity_match", False

    if tampering == "TAMPERED" and identity == "NOT_CHECKED":
        return "HIGH", "tampered_identity_not_checked", False

    if tampering == "REAL" and identity == "MATCH":
        return "LOW", "real_and_match", False

    if tampering == "REAL" and identity == "NOT_CHECKED":
        return "LOW", "real_identity_not_checked", False

    return "UNKNOWN", "unhandled_combination", True


def _verdict_for(
    tamper_status: str,
    identity_status: str,
    deepfake_status: str,
    validation_status: str,
    risk_level: str,
) -> tuple[str, str]:
    """Return a plain outcome label derived only from completed checks.

    VERIFIED means every requested check completed and none found an anomaly.
    A missing or unavailable check can never produce VERIFIED.
    """
    flagged = (
        tamper_status == "TAMPERED"
        or identity_status == "MISMATCH"
        or deepfake_status == "SUSPICIOUS"
        or validation_status == "FAIL"
        or risk_level == "HIGH"
    )
    if flagged:
        return (
            "FLAGGED",
            "One or more completed checks found suspicious evidence or a failed rule. Review the reasons and evidence, then escalate for manual investigation.",
        )

    tamper_unavailable = tamper_status == "MODEL_UNAVAILABLE"
    identity_unavailable = identity_status in {"MODEL_UNAVAILABLE", "LOW_QUALITY_FACE"}
    deepfake_unavailable = deepfake_status == "MODEL_UNAVAILABLE"

    if tamper_unavailable and identity_unavailable and deepfake_unavailable:
        return (
            "MODEL_UNAVAILABLE",
            "The requested verification models were unavailable. No check was treated as a pass. Manual review is required.",
        )

    incomplete = (
        tamper_unavailable
        or identity_unavailable
        or deepfake_unavailable
        or validation_status == "WARNING"
        or risk_level == "UNKNOWN"
    )
    if incomplete:
        return (
            "UNKNOWN",
            "At least one requested check did not complete or returned a warning, so the result is inconclusive. Unavailable checks are not passes. Manual review is required.",
        )

    if (
        risk_level == "LOW"
        and tamper_status == "REAL"
        and validation_status == "PASS"
        and identity_status in {"MATCH", "NOT_CHECKED"}
        and deepfake_status in {"CLEAR", "NOT_CHECKED"}
    ):
        return (
            "VERIFIED",
            "All requested checks completed and no anomaly was found by the available checks. This is a screening outcome, not a legal guarantee of authenticity.",
        )

    return (
        "UNKNOWN",
        "The available checks did not give a complete result. Manual review is required.",
    )


def _reasons_for(
    tampering: str,
    identity: str,
    deepfake: str,
    rule_id: str,
    extra: list[str],
) -> list[str]:
    reasons = list(extra)
    explanations = {
        "tampering_model_unavailable": (
            "The tampering classifier is unavailable, so document integrity "
            "could not be assessed. This is not treated as REAL."
        ),
        "identity_model_unavailable": (
            "Identity comparison could not be run. This is not treated as MATCH; "
            "manual review is required."
        ),
        "identity_low_quality_face": (
            "A face was detected but did not meet the configured quality threshold. "
            "Identity matching was not run; this is not treated as MATCH or MISMATCH "
            "and requires manual review or a better image."
        ),
        "tampered_identity_low_quality_face": (
            "The tampering classifier labelled the document TAMPERED, and face quality "
            "was too low for identity matching. Manual review is required."
        ),
        "tampered_identity_model_unavailable": (
            "The tampering classifier labelled the document TAMPERED, and the "
            "identity model is unavailable. Identity is not assumed to MATCH."
        ),
        "tampered_and_mismatch": (
            "Document tampering classifier detected probable manipulation, and "
            "identity comparison indicates a mismatch with the reference image."
        ),
        "real_document_identity_mismatch": (
            "The document was not labelled tampered, but identity comparison "
            "indicates a mismatch with the reference image."
        ),
        "tampered_but_identity_match": (
            "The tampering classifier labelled the document TAMPERED. An identity "
            "MATCH does not clear a tampering finding; screening risk stays elevated."
        ),
        "tampered_identity_not_checked": (
            "The tampering classifier labelled the document TAMPERED. Identity "
            "was not checked (no reference image or check skipped)."
        ),
        "real_and_match": (
            "On available signals, the tampering classifier labelled REAL and "
            "identity comparison labelled MATCH. This is an engineering screening "
            "outcome, not a guarantee of authenticity."
        ),
        "real_identity_not_checked": (
            "The tampering classifier labelled REAL. Identity was not checked."
        ),
        "real_match_deepfake_suspicious": (
            "Tampering and identity signals are clear, but the face/deepfake "
            "adapter flagged the portrait as suspicious. Treat as a screening cue only."
        ),
        "real_unchecked_identity_deepfake_suspicious": (
            "The document was labelled REAL, identity was not checked, and the "
            "face/deepfake adapter flagged the portrait as suspicious."
        ),
        "unhandled_combination": (
            "The combination of signals could not be mapped to a screening level."
        ),
    }
    text = explanations.get(rule_id)
    if text:
        reasons.append(text)

    if deepfake == "MODEL_UNAVAILABLE":
        reasons.append(
            "The face/deepfake adapter is unavailable. No deepfake probability was fabricated. "
            "Identity is still assessed through the V2 Buffalo_L path."
        )
    if not reasons:
        reasons.append(
            "No strong screening inconsistency was recorded; manual review "
            "remains appropriate for operational use."
        )
    return reasons


def assess_risk(
    tampering: Mapping[str, Any] | None,
    identity: Mapping[str, Any] | None = None,
    deepfake: Mapping[str, Any] | None = None,
    validation: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Combine tampering, identity, and deepfake states into a screening result.

    Parameters
    ----------
    tampering:
        Forensics dict. Expected keys (any subset):
        ``prediction`` (REAL / TAMPERED / MODEL UNAVAILABLE),
        ``tamper_probability`` or legacy ``tamper_probability_estimate``.
    identity:
        Optional identity dict. Expected keys:
        ``prediction`` or ``status`` (MATCH / MISMATCH / NOT_CHECKED /
        MODEL_UNAVAILABLE), optional ``match_probability``.
        ``None`` or ``{}`` means NOT_CHECKED.
    deepfake:
        Face adapter dict. Expected keys:
        ``prediction``, optional ``manipulation_probability_estimate``,
        optional ``face_count``.
    validation:
        Optional OCR/rule dict with ``checks`` and ``reasons`` (legacy API).

    Returns
    -------
    dict
        ``risk_level``, ``risk_score``, ``reasons``, ``signals``,
        ``requires_manual_review``, plus ``rule_id`` and a disclaimer.
    """
    tamper_payload = _as_dict(tampering)
    identity_payload = _as_dict(identity)
    deepfake_payload = _as_dict(deepfake)

    tamper_status = normalize_tampering(tamper_payload)
    identity_status = normalize_identity(identity if identity is not None else None)
    deepfake_status = normalize_deepfake(deepfake_payload)
    deepfake_probability = _optional_float(deepfake_payload, "manipulation_probability_estimate")

    tamper_probability = _optional_float(
        tamper_payload,
        "tamper_probability",
        "tamper_probability_estimate",
    )
    match_probability = _optional_float(
        identity_payload,
        "match_probability",
    )

    points = BASE_SCORE
    if tamper_status == "TAMPERED":
        points += POINTS_TAMPERED
    if identity_status == "MISMATCH":
        points += POINTS_IDENTITY_MISMATCH

    validation_points, validation_reasons = _validation_points(validation)
    points += validation_points

    metadata_payload = tamper_payload.get("metadata")
    metadata_flags: list[str] = []
    if isinstance(metadata_payload, Mapping):
        raw_flags = metadata_payload.get("flags")
        if isinstance(raw_flags, (list, tuple)):
            metadata_flags = [str(flag) for flag in raw_flags if flag]
    metadata_points = min(MAX_METADATA_POINTS, len(metadata_flags) * POINTS_METADATA_FLAG)
    points += metadata_points
    for flag in metadata_flags:
        validation_reasons.append(
            f"Image metadata flag: {flag.replace('_', ' ')}. This is a weak screening cue, not proof of manipulation."
        )

    if deepfake_payload.get("face_count") is not None and int(deepfake_payload.get("face_count") or 0) > 1:
        points += POINTS_MULTIPLE_FACES
        validation_reasons.append(
            "Multiple faces were detected; verify the portrait region."
        )

    if deepfake_status == "SUSPICIOUS":
        points += POINTS_DEEPFAKE_SUSPICIOUS

    risk_score = min(MAX_SCORE, max(0, int(points)))

    table_level, rule_id, unavailable_material = _decision_from_signals(
        tamper_status,
        identity_status,
        deepfake_status,
        tamper_probability,
    )
    score_level = _level_from_score(risk_score)

    if table_level == "UNKNOWN":
        risk_level = "UNKNOWN"
    else:
        risk_level = _combine_levels(table_level, score_level)

    requires_manual_review = risk_level in {"HIGH", "UNKNOWN"} or unavailable_material
    if risk_level == "MEDIUM":
        requires_manual_review = True
    if (
        identity_status in {"MODEL_UNAVAILABLE", "LOW_QUALITY_FACE"}
        or tamper_status == "MODEL_UNAVAILABLE"
        or deepfake_status == "MODEL_UNAVAILABLE"
    ):
        requires_manual_review = True

    reasons = _reasons_for(
        tamper_status,
        identity_status,
        deepfake_status,
        rule_id,
        validation_reasons,
    )

    # Evidence breakdown
    id_contrib = POINTS_IDENTITY_MISMATCH if identity_status == "MISMATCH" else 0
    tamper_contrib = POINTS_TAMPERED if tamper_status == "TAMPERED" else 0
    deepfake_contrib = POINTS_DEEPFAKE_SUSPICIOUS if deepfake_status == "SUSPICIOUS" else 0

    if identity is None and identity_status == "NOT_CHECKED":
        id_expl = (
            "Identity verification was not requested — no reference or selfie "
            "image was provided. Document-level checks (tampering, OCR, validation) "
            "were still performed."
        )
    else:
        id_expl = identity_payload.get("explanation") or explain_identity(
            decision=identity_status,
            impersonation_probability=identity_payload.get("impersonation_probability"),
            cosine_similarity=_optional_float(identity_payload, "cosine_similarity"),
            threshold=float(identity_payload.get("classification_threshold") or 0.936),
            reference_face_count=int(identity_payload.get("reference_face_count") or (1 if identity_status in {"MATCH", "MISMATCH", "LOW_QUALITY_FACE"} else 0)),
            presented_face_count=int(identity_payload.get("presented_face_count") or (1 if identity_status in {"MATCH", "MISMATCH", "LOW_QUALITY_FACE"} else 0)),
        )

    tamper_expl = tamper_payload.get("explanation") or explain_tampering(
        status=tamper_status,
        tamper_probability=tamper_probability,
        suspicious_regions_count=len(tamper_payload.get("suspicious_regions") or []),
    )

    from backend.services.explanation_service import explain_deepfake
    deepfake_expl = deepfake_payload.get("explanation") or explain_deepfake(
        status=deepfake_status,
        manipulation_probability=deepfake_probability,
        face_count=int(deepfake_payload.get("face_count") or (0 if deepfake_status == "NOT_CHECKED" else 1)),
    )

    checks = _as_dict(validation).get("checks", [])
    passed_checks = sum(1 for c in checks if str(c.get("status", "")).upper() == "PASS")
    failed_checks = sum(1 for c in checks if str(c.get("status", "")).upper() == "FAIL")
    warning_checks = sum(1 for c in checks if str(c.get("status", "")).upper() == "WARNING")
    validation_status = "FAIL" if failed_checks > 0 else ("WARNING" if warning_checks > 0 else "PASS")
    validation_expl = _as_dict(validation).get("explanation") or explain_validation(
        validation_status, passed_checks, failed_checks, warning_checks
    )

    signals_dict = {
        "tampering": tamper_status,
        "identity": identity_status,
        "deepfake": deepfake_status,
        "tamper_probability": tamper_probability,
        "match_probability": match_probability,
        "deepfake_manipulation_probability": deepfake_probability,
        "metadata_flags": metadata_flags,
    }

    verdict, verdict_explanation = _verdict_for(
        tamper_status,
        identity_status,
        deepfake_status,
        validation_status,
        risk_level,
    )

    summary_explanation, recommended_action = explain_overall_risk(
        risk_level, risk_score, signals_dict
    )
    if risk_level == "LOW" and requires_manual_review:
        # A requested signal was unavailable or incomplete. Do not tell an
        # investigator that automated verification passed in that case.
        recommended_action = (
            "Low automated screening risk, but manual review is required "
            "because one or more requested signals were unavailable or incomplete."
        )

    evidence_breakdown = {
        "identity": {
            "status": identity_status,
            "decision": identity_payload.get("decision") or identity_status,
            "contribution_points": id_contrib,
            "max_points": POINTS_IDENTITY_MISMATCH,
            "probability": match_probability,
            "cosine_similarity": _optional_float(identity_payload, "cosine_similarity"),
            "confidence_label": (
                "SIMILARITY SCORE"
                if _optional_float(identity_payload, "cosine_similarity") is not None
                else ("NOT AVAILABLE" if identity_status in {"MODEL_UNAVAILABLE", "NOT_CHECKED"} else "ENGINE OUTPUT")
            ),
            "limitations": (
                "Face similarity is a screening cue from a 1:1 comparison model. "
                "It is not proof of identity and not legal proof of impersonation."
            ),
            "explanation": id_expl,
        },
        "tampering": {
            "status": tamper_status,
            "contribution_points": tamper_contrib,
            "max_points": POINTS_TAMPERED,
            "probability": tamper_probability,
            "confidence_label": "HEURISTIC" if tamper_status != "MODEL_UNAVAILABLE" else "NOT AVAILABLE",
            "limitations": (
                "Document-image tampering uses an ELA-style compression heuristic, "
                "not a trained model. Re-saving and scan noise can cause similar cues."
            ),
            "metadata_flags": metadata_flags,
            "contribution_points_total": tamper_contrib + metadata_points,
            "explanation": tamper_expl,
        },
        "deepfake": {
            "status": deepfake_status,
            "contribution_points": deepfake_contrib,
            "max_points": POINTS_DEEPFAKE_SUSPICIOUS,
            "probability": deepfake_probability,
            "confidence_label": (
                "MODEL OUTPUT" if deepfake_status in {"CLEAR", "SUSPICIOUS"}
                else ("NOT REQUESTED" if deepfake_status == "NOT_CHECKED" else "NOT AVAILABLE")
            ),
            "limitations": (
                "Face manipulation and deepfake detection is a separate problem from "
                "document tampering. No verdict is made when the model is unavailable."
            ),
            "explanation": deepfake_expl,
        },
        "validation": {
            "status": validation_status,
            "contribution_points": validation_points,
            "max_points": POINTS_VALIDATION_FAIL,
            "passed_rules": passed_checks,
            "failed_rules": failed_checks,
            "warning_rules": warning_checks,
            "confidence_label": "RULE-BASED",
            "limitations": (
                "Validation checks test extracted OCR values and MRZ consistency. "
                "OCR misreads can cause false warnings."
            ),
            "explanation": validation_expl,
        },
        "summary_explanation": summary_explanation,
        "recommended_action": recommended_action,
    }

    result: dict[str, Any] = {
        "risk_level": risk_level,
        "risk_score": risk_score,
        "verdict": verdict,
        "verdict_explanation": verdict_explanation,
        "reasons": reasons,
        "signals": signals_dict,
        "evidence_breakdown": evidence_breakdown,
        "summary_explanation": summary_explanation,
        "recommended_action": recommended_action,
        "requires_manual_review": requires_manual_review,
        "rule_id": rule_id,
        "score_type": "engineering_screening_score",
        "disclaimer": (
            "risk_score is an engineering screening total, not a probability "
            "of fraud and not a statistically calibrated likelihood. "
            "Models were developed on synthetic data unless a caller states otherwise."
        ),
    }
    return result


def score(
    validation: dict,
    tampering: dict,
    deepfake: dict,
    identity: dict | None = None,
) -> tuple[int, str, list[str]]:
    """Legacy API used by ``backend.main`` and existing tests.

    Returns ``(risk_score, risk_level, reasons)``. Prefer ``assess_risk``
    for new code.
    """
    result = assess_risk(
        tampering=tampering,
        identity=identity,
        deepfake=deepfake,
        validation=validation,
    )
    return result["risk_score"], result["risk_level"], result["reasons"]
