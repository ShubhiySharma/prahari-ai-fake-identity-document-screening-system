"""Scan modes call only the backend services they request."""

from __future__ import annotations

import sys
import types

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.core import config
from backend.main import app


@pytest.fixture()
def client():
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(config, "API_KEY", None)
    with TestClient(app) as test_client:
        yield test_client
    monkeypatch.undo()


def _png_bytes():
    ok, encoded = cv2.imencode(".png", np.zeros((16, 16, 3), dtype=np.uint8))
    assert ok
    return encoded.tobytes()


def _install_pipeline_stubs(monkeypatch, tmp_path, *, identity_result=None):
    calls = {
        "ocr": 0,
        "barcode": 0,
        "tampering": 0,
        "deepfake": 0,
        "identity": 0,
    }
    results = tmp_path / "results"
    uploads = tmp_path / "uploads"
    results.mkdir()
    uploads.mkdir()
    original = uploads / "original.png"
    selfie = uploads / "selfie.png"
    original.write_bytes(b"original")
    selfie.write_bytes(b"selfie")

    monkeypatch.setattr(main, "RESULTS", results)
    monkeypatch.setattr(main, "UPLOADS", uploads)
    monkeypatch.setattr(main.cv2, "imread", lambda _path: np.zeros((16, 16, 3), dtype=np.uint8))
    monkeypatch.setattr(main.cv2, "imwrite", lambda _path, _image: True)
    monkeypatch.setattr(main, "preprocess", lambda image: image)

    def fake_ocr(_path):
        calls["ocr"] += 1
        return {"status": "ok", "fields": {"id_number": {"value": "SPEC-1234"}}}

    def fake_barcode(_image, _ocr):
        calls["barcode"] += 1
        return {
            "detected": False,
            "symbology": None,
            "raw_value": None,
            "matches_ocr_id": None,
            "status": "not_detected",
        }

    def fake_tampering(_image):
        calls["tampering"] += 1
        return (
            {"status": "CHECKED", "prediction": "REAL", "mode": "DEMO HEURISTIC"},
            np.zeros((16, 16, 3), dtype=np.uint8),
        )

    deepfake_module = types.ModuleType("backend.services.deepfake_service")

    def fake_deepfake(_image):
        calls["deepfake"] += 1
        return {
            "status": "SUCCESS",
            "prediction": "CLEAR",
            "manipulation_probability_estimate": 0.1,
            "face_count": 1,
        }

    deepfake_module.analyze_deepfake = fake_deepfake
    identity_module = types.ModuleType("backend.services.identity_v2_service")

    def fake_verify(_document, _selfie_image):
        calls["identity"] += 1
        return identity_result or {
            "status": "SUCCESS",
            "prediction": "MATCH",
            "decision": "MATCH",
            "match_probability": 0.95,
            "impersonation_probability": 0.05,
            "cosine_similarity": 0.8,
            "classification_threshold": 0.5,
            "explanation": "Identity is consistent.",
        }

    identity_module.verify_identity = fake_verify

    face_match_module = types.ModuleType("backend.services.face_match_service")
    face_match_module.verify_faces = fake_verify
    monkeypatch.setitem(sys.modules, "backend.services.deepfake_service", deepfake_module)
    monkeypatch.setitem(sys.modules, "backend.services.identity_v2_service", identity_module)
    monkeypatch.setitem(sys.modules, "backend.services.face_match_service", face_match_module)
    monkeypatch.setattr(main, "extract_fields", fake_ocr)
    monkeypatch.setattr(main, "screen_barcode", fake_barcode)
    monkeypatch.setattr(main, "validate", lambda _ocr: {"status": "PASS", "checks": [], "reasons": []})
    monkeypatch.setattr(main, "analyze_tampering", fake_tampering)
    return calls, original, selfie


def test_quick_mode_skips_barcode_deepfake_and_identity(monkeypatch, tmp_path):
    calls, original, selfie = _install_pipeline_stubs(monkeypatch, tmp_path)
    result = main.analyze_sync(original, selfie, "quick")
    assert calls == {"ocr": 1, "barcode": 0, "tampering": 1, "deepfake": 0, "identity": 0}
    assert result.scan_mode == "quick"
    assert result.created_at
    assert result.barcode["status"] == "skipped"
    assert result.deepfake["status"] == "NOT_CHECKED"
    assert result.face_match is None


def test_integrity_mode_runs_barcode_but_not_face_models(monkeypatch, tmp_path):
    calls, original, selfie = _install_pipeline_stubs(monkeypatch, tmp_path)
    result = main.analyze_sync(original, selfie, "integrity")
    assert calls == {"ocr": 1, "barcode": 1, "tampering": 1, "deepfake": 0, "identity": 0}
    assert result.scan_mode == "integrity"
    assert result.deepfake["status"] == "NOT_CHECKED"
    assert result.face_match is None


def test_full_mode_runs_all_signals_with_selfie(monkeypatch, tmp_path):
    calls, original, selfie = _install_pipeline_stubs(monkeypatch, tmp_path)
    result = main.analyze_sync(original, selfie, "full")
    assert calls == {"ocr": 1, "barcode": 1, "tampering": 1, "deepfake": 1, "identity": 1}
    assert result.scan_mode == "full"
    assert result.face_match["prediction"] == "MATCH"
    assert result.barcode["status"] == "not_detected"


def test_identity_mode_runs_identity_and_selfie_deepfake_without_barcode(monkeypatch, tmp_path):
    calls, original, selfie = _install_pipeline_stubs(monkeypatch, tmp_path)
    result = main.analyze_sync(original, selfie, "identity")
    assert calls == {"ocr": 1, "barcode": 0, "tampering": 1, "deepfake": 1, "identity": 1}
    assert result.scan_mode == "identity"
    assert result.barcode["status"] == "skipped"
    assert result.face_match["prediction"] == "MATCH"


def test_identity_mode_requires_selfie_before_saving_files(client, monkeypatch, tmp_path):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    monkeypatch.setattr(main, "UPLOADS", uploads)
    response = client.post(
        "/api/analyze",
        files={"document": ("doc.png", _png_bytes(), "image/png")},
        data={"scan_mode": "identity"},
    )
    assert response.status_code == 422
    assert "reference face" in response.json()["detail"].lower()
    assert list(uploads.iterdir()) == []


def test_invalid_scan_mode_is_rejected(client):
    response = client.post(
        "/api/analyze",
        files={"document": ("doc.png", _png_bytes(), "image/png")},
        data={"scan_mode": "turbo"},
    )
    assert response.status_code == 422
