import pytest

from backend.services.explanation_service import (
    explain_deepfake,
    explain_identity,
    explain_overall_risk,
    explain_tampering,
    explain_validation,
)


@pytest.mark.parametrize(
    ("reference_faces", "presented_faces", "expected"),
    [
        (
            0,
            0,
            "No human face was detected in either the identity document or the reference selfie image.",
        ),
        (
            0,
            1,
            "The reference selfie contains a valid human face (1 face detected), but no face portrait was detected in the identity document (0 faces). Biometric 1:1 face matching cannot proceed without a document portrait. Document integrity and OCR checks were evaluated independently.",
        ),
        (
            1,
            0,
            "A portrait face was detected in the identity document (1 face), but no human face was detected in the uploaded selfie/reference image (0 faces). Identity verification requires a detectable face in the presented reference image.",
        ),
        (
            2,
            2,
            "Multiple faces were detected in the document image (2 faces), reference selfie (2 faces). Verification requires exactly one identifiable face.",
        ),
    ],
)
def test_identity_face_count_explanations(reference_faces, presented_faces, expected):
    assert explain_identity(
        "MATCH", 0.1, 0.8, 0.5, reference_faces, presented_faces
    ) == expected


def test_identity_match_includes_available_scores():
    explanation = explain_identity(" match ", 0.08, 0.91, 0.5, 1, 1)

    assert explanation == (
        "Identity appears consistent with the reference image (cosine similarity: 0.910). "
        "The verification model assigned an impersonation probability of 8.0%, "
        "remaining well below the decision threshold of 0.500."
    )


def test_identity_match_without_scores_uses_fallback_wording():
    explanation = explain_identity("MATCH", None, None, 0.5, 1, 1)

    assert "a low impersonation score" in explanation
    assert "below the decision threshold of 0.500" in explanation


def test_identity_mismatch_with_moderate_similarity_explains_cue():
    explanation = explain_identity("MISMATCH", 0.9, 0.42, 0.5, 1, 1)

    assert "moderate facial similarity" in explanation
    assert "high impersonation probability of 90.0%" in explanation
    assert "exceeding the 0.500 threshold" in explanation


def test_identity_mismatch_without_moderate_similarity_and_unknown():
    mismatch = explain_identity("IMPERSONATION", 0.9, 0.2, 0.5, 1, 1)
    unknown = explain_identity("PENDING", None, None, 0.5, 1, 1)

    assert mismatch.startswith("The presented face diverges significantly")
    assert "high impersonation probability of 90.0%" in mismatch
    assert unknown == (
        "Identity verification model was unavailable or did not return a definitive verdict. "
        "Manual inspection required."
    )


@pytest.mark.parametrize(
    ("status", "probability", "regions", "expected"),
    [
        (
            "TAMPERED",
            0.8,
            2,
            "Document exhibits visual inconsistencies with an estimated manipulation probability of 80.0%. 2 anomalous compression/texture region(s) were highlighted. Compression cues may reflect ordinary digital artifacts and are not proof of manipulation.",
        ),
        (
            "REAL",
            0.1,
            0,
            "Document has a low manipulation probability (10.0%). No localized compression anomalies were flagged. Compression cues are not proof of manipulation.",
        ),
        (
            "REAL",
            None,
            1,
            "Document has a low manipulation score. 1 localized compression-inconsistency region(s) were highlighted. Compression cues are not proof of manipulation.",
        ),
        (
            "UNKNOWN",
            None,
            0,
            "Tampering analysis model was unavailable or produced an inconclusive result. Manual document review recommended.",
        ),
    ],
)
def test_tampering_explanation_branches(status, probability, regions, expected):
    assert explain_tampering(status, probability, regions) == expected


@pytest.mark.parametrize(
    ("status", "probability", "face_count", "expected"),
    [
        (
            "CLEAR",
            None,
            0,
            "Deepfake analysis was not performed because no face was present in the analyzed image. This is expected for documents without a portrait photo. Other document-level checks were still applied.",
        ),
        (
            "NOT_CHECKED",
            None,
            1,
            "Deepfake analysis was not performed because no face was present in the analyzed image. This is expected for documents without a portrait photo. Other document-level checks were still applied.",
        ),
        (
            "SUSPICIOUS",
            0.75,
            1,
            "Facial portrait exhibits synthetic generation or digital manipulation artifacts (synthetic probability: 75.0%). Review for deepfake or face-swap cues.",
        ),
        (
            "SUSPICIOUS",
            None,
            1,
            "Facial portrait exhibits synthetic generation or digital manipulation artifacts. Review for deepfake or face-swap cues.",
        ),
        (
            "CLEAR",
            None,
            1,
            "Facial portrait shows natural texture and gradient consistency. No synthetic manipulation artifacts were detected.",
        ),
        (
            "UNKNOWN",
            None,
            1,
            "Face authenticity model was unavailable. Biometric portrait requires manual visual inspection.",
        ),
    ],
)
def test_deepfake_explanation_branches(status, probability, face_count, expected):
    assert explain_deepfake(status, probability, face_count) == expected


def test_validation_explanation_covers_failure_warning_and_pass():
    assert explain_validation("FAIL", 2, 1, 3) == (
        "Document rule validation failed: 1 rule(s) failed and 3 warning(s) flagged out of 6 checks."
    )
    assert explain_validation("WARNING", 2, 0, 1) == (
        "Document rule validation passed with caveats: 1 warning(s) flagged across structured fields."
    )
    assert explain_validation("PASS", 3, 0, 0) == (
        "All 3 structured document validation rules passed successfully."
    )


@pytest.mark.parametrize(
    ("level", "signals", "expected_summary", "expected_action"),
    [
        (
            "LOW",
            {},
            "Screening score of 12/100 indicates low overall risk. Automated checks found no significant evidence of identity impersonation or physical document tampering.",
            "Verification Passed — standard automated processing may proceed.",
        ),
        (
            "MEDIUM",
            {"identity": "MISMATCH", "tampering": "TAMPERED"},
            "Screening score of 45/100 indicates elevated risk. Flagged signals: Identity Impersonation, Document Tampering. Automated signals suggest anomalies that warrant human verification before proceeding.",
            "Manual Review Required — secondary verification recommended.",
        ),
        (
            "MEDIUM",
            {},
            "Screening score of 45/100 indicates elevated risk. Automated signals suggest anomalies that warrant human verification before proceeding.",
            "Manual Review Required — secondary verification recommended.",
        ),
        (
            "HIGH",
            {"identity": "IMPERSONATION"},
            "Screening score of 90/100 indicates severe risk. High-severity indicators: Identity Impersonation. Multiple screening cues indicate potential fraudulent manipulation or identity impersonation.",
            "High Risk Alert — thorough forensic and biometric investigation required.",
        ),
        (
            "OTHER",
            {},
            "Screening completed with unknown status (score 90/100). One or more required analytical models were unavailable or inputs were incomplete.",
            "Manual Review Required — automated verdict unavailable.",
        ),
    ],
)
def test_overall_risk_explanation_branches(level, signals, expected_summary, expected_action):
    assert explain_overall_risk(level, 90 if level == "OTHER" else {
        "LOW": 12,
        "MEDIUM": 45,
        "HIGH": 90,
    }[level], signals) == (expected_summary, expected_action)
