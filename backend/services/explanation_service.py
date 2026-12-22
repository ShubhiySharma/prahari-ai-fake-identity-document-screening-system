"""
Explainability Service for AI-Based Fake Identity & Document Screening.

Generates human-readable, non-technical, objective explanations and recommendations
for screening cues across identity verification, tampering, and rule validation.
"""

from __future__ import annotations

from typing import Any, Mapping


def explain_identity(
    decision: str,
    impersonation_probability: float | None,
    cosine_similarity: float | None,
    threshold: float,
    reference_face_count: int,
    presented_face_count: int,
    face_quality_issues: list[str] | None = None,
) -> str:
    """Produce a human-readable explanation for identity verification results."""
    decision_clean = str(decision or "").strip().upper()

    if reference_face_count == 0 and presented_face_count == 0:
        return "No human face was detected in either the identity document or the reference selfie image."

    if reference_face_count == 0 and presented_face_count >= 1:
        return (
            f"The reference selfie contains a valid human face ({presented_face_count} face detected), "
            "but no face portrait was detected in the identity document (0 faces). "
            "Biometric 1:1 face matching cannot proceed without a document portrait. "
            "Document integrity and OCR checks were evaluated independently."
        )

    if reference_face_count >= 1 and presented_face_count == 0:
        return (
            f"A portrait face was detected in the identity document ({reference_face_count} face), "
            "but no human face was detected in the uploaded selfie/reference image (0 faces). "
            "Identity verification requires a detectable face in the presented reference image."
        )

    if reference_face_count > 1 or presented_face_count > 1:
        multi = []
        if reference_face_count > 1:
            multi.append(f"document image ({reference_face_count} faces)")
        if presented_face_count > 1:
            multi.append(f"reference selfie ({presented_face_count} faces)")
        return f"Multiple faces were detected in the {', '.join(multi)}. Verification requires exactly one identifiable face."

    if decision_clean in {"LOW_QUALITY_FACE", "LOW QUALITY FACE"}:
        detail = f" Details: {'; '.join(face_quality_issues)}." if face_quality_issues else ""
        return (
            "A face was detected, but its quality is below the configured threshold "
            "for reliable identity matching. Identity was not matched or classified "
            "as a mismatch. Use a clearer, larger, front-facing image, or require "
            f"manual review.{detail}"
        )

    if decision_clean == "MATCH":
        cos_text = f" (cosine similarity: {cosine_similarity:.3f})" if cosine_similarity is not None else ""
        prob_text = f"impersonation probability of {impersonation_probability:.1%}" if impersonation_probability is not None else "a low impersonation score"
        return (
            f"Identity appears consistent with the reference image{cos_text}. "
            f"The verification model assigned an {prob_text}, remaining well below the decision threshold of {threshold:.3f}."
        )

    if decision_clean in {"IMPERSONATION", "MISMATCH"}:
        prob_text = f"a high impersonation probability of {impersonation_probability:.1%}" if impersonation_probability is not None else "a high impersonation score"
        if cosine_similarity is not None and cosine_similarity >= 0.30:
            return (
                f"Although the faces share moderate facial similarity (cosine similarity: {cosine_similarity:.3f}), "
                f"the 513-feature verification model assigned {prob_text}, exceeding the {threshold:.3f} threshold and indicating an impersonation attempt."
            )
        cos_text = f" (cosine similarity: {cosine_similarity:.3f})" if cosine_similarity is not None else ""
        return (
            f"The presented face diverges significantly from the reference identity{cos_text}. "
            f"The verification model assigned {prob_text}, exceeding the threshold of {threshold:.3f}."
        )

    return "Identity verification model was unavailable or did not return a definitive verdict. Manual inspection required."


def explain_tampering(
    status: str,
    tamper_probability: float | None,
    suspicious_regions_count: int = 0,
) -> str:
    """Produce an explanation for document tampering / ELA analysis."""
    status_clean = str(status or "").strip().upper()

    if status_clean == "TAMPERED":
        prob_text = f"estimated manipulation probability of {tamper_probability:.1%}" if tamper_probability is not None else "elevated manipulation score"
        reg_text = f" {suspicious_regions_count} anomalous compression/texture region(s) were highlighted." if suspicious_regions_count > 0 else ""
        return f"Document exhibits visual inconsistencies with an {prob_text}.{reg_text} Compression cues may reflect ordinary digital artifacts and are not proof of manipulation."

    if status_clean == "REAL":
        prob_text = f"low manipulation probability ({tamper_probability:.1%})" if tamper_probability is not None else "low manipulation score"
        reg_text = (f"{suspicious_regions_count} localized compression-inconsistency region(s) were highlighted."
                    if suspicious_regions_count else "No localized compression anomalies were flagged.")
        return f"Document has a {prob_text}. {reg_text} Compression cues are not proof of manipulation."

    return "Tampering analysis model was unavailable or produced an inconclusive result. Manual document review recommended."


def explain_deepfake(
    status: str,
    manipulation_probability: float | None,
    face_count: int = 0,
) -> str:
    """Produce an explanation for face authenticity / deepfake analysis."""
    status_clean = str(status or "").strip().upper()

    if face_count == 0 or status_clean == "NOT_CHECKED":
        return (
            "Deepfake analysis was not performed because no face was present "
            "in the analyzed image. This is expected for documents without a "
            "portrait photo. Other document-level checks were still applied."
        )

    if status_clean == "SUSPICIOUS":
        prob_text = f" (synthetic probability: {manipulation_probability:.1%})" if manipulation_probability is not None else ""
        return f"Facial portrait exhibits synthetic generation or digital manipulation artifacts{prob_text}. Review for deepfake or face-swap cues."

    if status_clean == "CLEAR":
        return "Facial portrait shows natural texture and gradient consistency. No synthetic manipulation artifacts were detected."

    return "Face authenticity model was unavailable. Biometric portrait requires manual visual inspection."


def explain_validation(
    validation_status: str,
    passed_count: int,
    failed_count: int,
    warning_count: int,
) -> str:
    """Produce an explanation for structured OCR rule validation."""
    if failed_count > 0:
        return f"Document rule validation failed: {failed_count} rule(s) failed and {warning_count} warning(s) flagged out of {passed_count + failed_count + warning_count} checks."
    if warning_count > 0:
        return f"Document rule validation passed with caveats: {warning_count} warning(s) flagged across structured fields."
    return f"All {passed_count} structured document validation rules passed successfully."


def explain_overall_risk(
    risk_level: str,
    risk_score: int,
    signals: Mapping[str, Any],
) -> tuple[str, str]:
    """
    Produce high-level summary explanation and recommended investigator action.
    
    Returns: (summary_explanation, recommended_action)
    """
    level = str(risk_level or "").strip().upper()
    tamper = str(signals.get("tampering") or "NOT_CHECKED").upper()
    identity = str(signals.get("identity") or "NOT_CHECKED").upper()
    flagged_reasons = []
    if identity in {"MISMATCH", "IMPERSONATION"}:
        flagged_reasons.append("Identity Impersonation")
    if identity == "LOW_QUALITY_FACE":
        flagged_reasons.append("Low-Quality Face")
    if tamper == "TAMPERED":
        flagged_reasons.append("Document Tampering")

    if level == "LOW":
        summary = (
            f"Screening score of {risk_score}/100 indicates low overall risk. "
            "Automated checks found no significant evidence of identity impersonation or physical document tampering."
        )
        action = "Verification Passed — standard automated processing may proceed."
    elif level == "MEDIUM":
        reasons_text = f" Flagged signals: {', '.join(flagged_reasons)}." if flagged_reasons else ""
        summary = (
            f"Screening score of {risk_score}/100 indicates elevated risk.{reasons_text} "
            "Automated signals suggest anomalies that warrant human verification before proceeding."
        )
        action = "Manual Review Required — secondary verification recommended."
    elif level == "HIGH":
        reasons_text = f" High-severity indicators: {', '.join(flagged_reasons)}." if flagged_reasons else ""
        summary = (
            f"Screening score of {risk_score}/100 indicates severe risk.{reasons_text} "
            "Multiple screening cues indicate potential fraudulent manipulation or identity impersonation."
        )
        action = "High Risk Alert — thorough forensic and biometric investigation required."
    else:  # UNKNOWN
        summary = (
            f"Screening completed with unknown status (score {risk_score}/100). "
            "One or more required analytical models were unavailable or inputs were incomplete."
        )
        action = "Manual Review Required — automated verdict unavailable."

    return summary, action
