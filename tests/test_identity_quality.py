"""Face-quality gate before identity matching (issue #44)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from backend.core import config
from backend.services import identity_v2_service as identity
from backend.services.explanation_service import explain_identity
from backend.services.risk import assess_risk, normalize_identity


def _embedding(index: int) -> np.ndarray:
    vector = np.zeros(512, dtype=np.float32)
    vector[index] = 1.0
    return vector


class FakeFace:
    def __init__(self, embedding=None, det_score=0.99, bbox=(10, 10, 110, 110)):
        self.embedding = embedding if embedding is not None else _embedding(0)
        self.det_score = det_score
        self.bbox = np.array(bbox, dtype=float)


class FakeAnalyzer:
    def __init__(self, doc_faces, selfie_faces):
        self.doc_faces = doc_faces
        self.selfie_faces = selfie_faces

    def get(self, image):
        return self.doc_faces if int(image[0, 0, 0]) == 1 else self.selfie_faces


class FakeModel:
    def __init__(self, probability=0.05):
        self.probability = probability
        self.calls = 0

    def predict_proba(self, features):
        self.calls += 1
        return np.array([[1.0 - self.probability, self.probability]])


@pytest.fixture()
def setup(monkeypatch):
    def configure(doc_faces, selfie_faces, probability=0.05):
        model = FakeModel(probability)
        package = {
            "classification_threshold": 0.5,
            "model": model,
            "model_version": "TEST_V2",
        }
        analyzer = FakeAnalyzer(doc_faces, selfie_faces)
        monkeypatch.setattr(identity, "get_v2_model_package", lambda: package)
        monkeypatch.setattr(identity, "get_face_analyzer", lambda: analyzer)
        doc_image = np.ones((20, 20, 3), dtype=np.uint8)
        selfie_image = np.full((20, 20, 3), 2, dtype=np.uint8)
        return doc_image, selfie_image, model

    return configure


def test_config_parsers_accept_and_reject_values():
    assert config.parse_score_threshold("SCORE", None, 0.0) == 0.0
    assert config.parse_score_threshold("SCORE", "", 0.0) == 0.0
    assert config.parse_score_threshold("SCORE", "0.75", 0.0) == 0.75
    assert config.parse_score_threshold("SCORE", "1", 0.0) == 1.0
    for bad in ("-0.1", "1.1", "abc"):
        with pytest.raises(ValueError, match="SCORE"):
            config.parse_score_threshold("SCORE", bad, 0.0)

    assert config.parse_non_negative_int("SIZE", None, 0) == 0
    assert config.parse_non_negative_int("SIZE", "48", 0) == 48
    assert config.parse_non_negative_int("SIZE", "0", 0) == 0
    for bad in ("-1", "1.5", "abc"):
        with pytest.raises(ValueError, match="SIZE"):
            config.parse_non_negative_int("SIZE", bad, 0)


def test_default_thresholds_are_disabled(monkeypatch, setup):
    monkeypatch.setattr(config, "IDENTITY_MIN_DETECTION_SCORE", 0.0)
    monkeypatch.setattr(config, "IDENTITY_MIN_FACE_SIZE_PX", 0)
    doc = FakeFace(det_score=0.01, bbox=(0, 0, 5, 5))
    selfie = FakeFace(det_score=0.01, bbox=(0, 0, 5, 5))
    doc_image, selfie_image, model = setup([doc], [selfie], probability=0.05)

    result = identity.verify_identity(doc_image, selfie_image)
    assert result["status"] == "SUCCESS"
    assert result["decision"] == "MATCH"
    assert result["prediction"] == "MATCH"
    assert model.calls == 1


def test_low_detection_score_returns_low_quality(monkeypatch, setup):
    monkeypatch.setattr(config, "IDENTITY_MIN_DETECTION_SCORE", 0.5)
    monkeypatch.setattr(config, "IDENTITY_MIN_FACE_SIZE_PX", 0)
    doc = FakeFace(det_score=0.2, bbox=(10, 10, 110, 110))
    selfie = FakeFace(det_score=0.95, bbox=(10, 10, 110, 110))
    doc_image, selfie_image, model = setup([doc], [selfie])

    result = identity.verify_identity(doc_image, selfie_image)
    assert result["status"] == "LOW_QUALITY_FACE"
    assert result["decision"] == "UNKNOWN"
    assert result["prediction"] == "LOW QUALITY FACE"
    assert result["face_detected"] is True
    assert result["impersonation_probability"] is None
    assert result["match_probability"] is None
    assert result["cosine_similarity"] is None
    assert result["document_detection_score"] == pytest.approx(0.2)
    assert result["selfie_detection_score"] == pytest.approx(0.95)
    assert result["quality"]["passed"] is False
    assert result["quality"]["document"]["passed"] is False
    assert "detection_score_below_minimum" in result["quality"]["document"]["failures"]
    assert result["quality"]["selfie"]["passed"] is True
    assert "quality" in result["explanation"].lower()
    assert model.calls == 0
    assert "embedding" not in result
    assert result["embedding_dimension"] == 512
    serialized = json.dumps(result)
    assert "path" not in serialized.lower()


def test_small_box_returns_low_quality_and_reports_size(monkeypatch, setup):
    monkeypatch.setattr(config, "IDENTITY_MIN_DETECTION_SCORE", 0.0)
    monkeypatch.setattr(config, "IDENTITY_MIN_FACE_SIZE_PX", 40)
    doc = FakeFace(det_score=0.99, bbox=(0, 0, 20, 30))
    selfie = FakeFace(det_score=0.99, bbox=(0, 0, 100, 100))
    doc_image, selfie_image, model = setup([doc], [selfie])

    result = identity.verify_identity(doc_image, selfie_image)
    assert result["status"] == "LOW_QUALITY_FACE"
    document_quality = result["quality"]["document"]
    assert document_quality["width"] == 20.0
    assert document_quality["height"] == 30.0
    assert document_quality["size_px"] == 20.0
    assert document_quality["bbox"] == [0.0, 0.0, 20.0, 30.0]
    assert "face_size_below_minimum" in document_quality["failures"]
    assert model.calls == 0


def test_both_sides_failing_reports_both(monkeypatch, setup):
    monkeypatch.setattr(config, "IDENTITY_MIN_DETECTION_SCORE", 0.6)
    monkeypatch.setattr(config, "IDENTITY_MIN_FACE_SIZE_PX", 40)
    doc = FakeFace(det_score=0.3, bbox=(0, 0, 20, 20))
    selfie = FakeFace(det_score=0.3, bbox=(0, 0, 20, 20))
    doc_image, selfie_image, model = setup([doc], [selfie])

    result = identity.verify_identity(doc_image, selfie_image)
    assert result["status"] == "LOW_QUALITY_FACE"
    assert result["quality"]["document"]["passed"] is False
    assert result["quality"]["selfie"]["passed"] is False
    assert set(result["quality"]["document"]["failures"]) == {
        "detection_score_below_minimum",
        "face_size_below_minimum",
    }
    assert "document face" in result["note"]
    assert "reference selfie face" in result["note"]
    assert model.calls == 0


def test_high_quality_face_still_matches(monkeypatch, setup):
    monkeypatch.setattr(config, "IDENTITY_MIN_DETECTION_SCORE", 0.6)
    monkeypatch.setattr(config, "IDENTITY_MIN_FACE_SIZE_PX", 40)
    doc = FakeFace(det_score=0.99, bbox=(0, 0, 100, 100))
    selfie = FakeFace(det_score=0.99, bbox=(0, 0, 100, 100))
    doc_image, selfie_image, model = setup([doc], [selfie], probability=0.05)

    result = identity.verify_identity(doc_image, selfie_image)
    assert result["status"] == "SUCCESS"
    assert result["decision"] == "MATCH"
    assert model.calls == 1


def test_explanation_for_low_quality_face():
    text = explain_identity(
        decision="LOW_QUALITY_FACE",
        impersonation_probability=None,
        cosine_similarity=None,
        threshold=0.5,
        reference_face_count=1,
        presented_face_count=1,
        face_quality_issues=["document face: face_size_below_minimum"],
    )
    assert "below the configured threshold" in text
    assert "manual review" in text
    assert "face_size_below_minimum" in text


def test_risk_normalizes_low_quality_face():
    assert normalize_identity({"prediction": "LOW QUALITY FACE"}) == "LOW_QUALITY_FACE"
    assert normalize_identity({"status": "LOW_QUALITY_FACE"}) == "LOW_QUALITY_FACE"
    assert normalize_identity({"decision": "UNKNOWN", "prediction": "LOW QUALITY FACE"}) == "LOW_QUALITY_FACE"


def test_risk_treats_low_quality_face_as_inconclusive():
    result = assess_risk(
        tampering={"prediction": "REAL", "tamper_probability": 0.05},
        identity={
            "status": "LOW_QUALITY_FACE",
            "decision": "UNKNOWN",
            "prediction": "LOW QUALITY FACE",
        },
        deepfake={"prediction": "CLEAR"},
    )
    assert result["signals"]["identity"] == "LOW_QUALITY_FACE"
    assert result["risk_level"] == "UNKNOWN"
    assert result["requires_manual_review"] is True
    assert result["rule_id"] == "identity_low_quality_face"
    assert result["risk_score"] < 30  # no mismatch points invented
    assert any("quality threshold" in reason.lower() for reason in result["reasons"])
    assert result["evidence_breakdown"]["identity"]["status"] == "LOW_QUALITY_FACE"


def test_risk_combines_tampered_and_low_quality_face_as_high():
    result = assess_risk(
        tampering={"prediction": "TAMPERED", "tamper_probability": 0.9},
        identity={"status": "LOW_QUALITY_FACE", "decision": "UNKNOWN"},
        deepfake={"prediction": "CLEAR"},
    )
    assert result["signals"]["identity"] == "LOW_QUALITY_FACE"
    assert result["risk_level"] == "HIGH"
    assert result["requires_manual_review"] is True
    assert result["rule_id"] == "tampered_identity_low_quality_face"


def test_frontend_handles_low_quality_status():
    app_js = Path("frontend/js/app.js").read_text(encoding="utf-8")
    assert "LOW_QUALITY_FACE" in app_js
    assert "Face quality too low" in app_js
