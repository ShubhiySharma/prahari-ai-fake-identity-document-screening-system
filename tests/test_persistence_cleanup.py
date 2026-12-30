"""Tests for atomic result persistence and per-request artifact cleanup (#37)."""

import json
import logging
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.core import config


def _png_bytes() -> bytes:
    image = np.full((32, 32, 3), 127, dtype=np.uint8)
    encoded, payload = cv2.imencode(".png", image)
    assert encoded
    return payload.tobytes()


@pytest.fixture
def env(monkeypatch, tmp_path):
    uploads = tmp_path / "uploads"
    results = tmp_path / "results"
    jobs = tmp_path / "jobs"
    uploads.mkdir()
    results.mkdir()
    jobs.mkdir()
    (uploads / ".gitkeep").write_text("", encoding="utf-8")
    (results / ".gitkeep").write_text("", encoding="utf-8")
    (uploads / "existing.png").write_bytes(b"preexisting-upload")
    (results / "existing.json").write_text('{"id": "existing"}', encoding="utf-8")

    monkeypatch.setattr(config, "API_KEY", None)
    monkeypatch.setattr(main, "UPLOADS", uploads)
    monkeypatch.setattr(main, "RESULTS", results)
    monkeypatch.setattr(main, "JOBS", jobs)
    monkeypatch.setattr(main.audit_store, "record_run", lambda _meta: None)

    async def inline_analysis(_app, function, *args):
        return function(*args)

    monkeypatch.setattr(main, "run_analysis", inline_analysis)

    def _mock_preprocess(image):
        return image

    def _mock_ocr(_path):
        return {"status": "ok", "fields": {"name": "Jane Doe"}}

    def _mock_validate(_ocr):
        return {"status": "PASS", "checks": [], "reasons": []}

    def _mock_barcode(_image, _ocr):
        return {"detected": False, "status": "not_detected"}

    def _mock_tampering(image):
        return {"status": "CHECKED", "prediction": "REAL"}, image

    def _mock_metadata(_path):
        return {"format": "PNG"}

    def _mock_risk(**_kwargs):
        return {
            "risk_level": "LOW",
            "risk_score": 10,
            "reasons": [],
            "signals": {"tampering": "CHECKED", "identity": "SKIPPED", "deepfake": "SKIPPED"},
            "evidence_breakdown": {"validation": {"status": "PASS"}},
            "requires_manual_review": False,
        }

    monkeypatch.setattr(main, "preprocess", _mock_preprocess)
    monkeypatch.setattr(main, "extract_fields", _mock_ocr)
    monkeypatch.setattr(main, "validate", _mock_validate)
    monkeypatch.setattr(main, "screen_barcode", _mock_barcode)
    monkeypatch.setattr(main, "analyze_tampering", _mock_tampering)
    monkeypatch.setattr(main, "analyze_metadata", _mock_metadata)
    monkeypatch.setattr(main, "assess_risk", _mock_risk)

    with TestClient(main.app, raise_server_exceptions=False) as client:
        yield client, uploads, results


def _assert_only_preexisting(uploads: Path, results: Path) -> None:
    assert {p.name for p in uploads.iterdir()} == {".gitkeep", "existing.png"}
    assert {p.name for p in results.iterdir()} == {".gitkeep", "existing.json"}
    assert (uploads / "existing.png").read_bytes() == b"preexisting-upload"
    assert (results / "existing.json").read_text(encoding="utf-8") == '{"id": "existing"}'


def test_analyze_success_persists_complete_artifacts(env):
    client, uploads, results = env
    png = _png_bytes()

    resp = client.post(
        "/api/analyze",
        data={"scan_mode": "integrity"},
        files={"document": ("doc.png", png, "image/png")},
    )
    assert resp.status_code == 200
    body = resp.json()
    result_id = body["id"]

    result_file = results / f"{result_id}.json"
    assert result_file.is_file()
    stored = json.loads(result_file.read_text(encoding="utf-8"))
    assert stored["id"] == result_id
    assert (results / f"{result_id}_processed.jpg").is_file()
    assert (results / f"{result_id}_heatmap.jpg").is_file()
    assert len([p for p in uploads.iterdir() if p.suffix == ".png" and p.name != "existing.png"]) == 1


def test_analyze_failure_cleans_all_request_artifacts_and_preserves_existing(env, monkeypatch):
    client, uploads, results = env
    png = _png_bytes()

    def boom(_kwargs=None, **_kw):
        raise RuntimeError("simulated risk engine failure")

    monkeypatch.setattr(main, "assess_risk", boom)

    resp = client.post(
        "/api/analyze",
        data={"scan_mode": "integrity"},
        files={"document": ("doc.png", png, "image/png")},
    )
    assert resp.status_code == 500
    assert resp.json()["error_code"] == "INTERNAL_ERROR"
    _assert_only_preexisting(uploads, results)


def test_analyze_selfie_failure_cleans_document_upload(env):
    client, uploads, results = env
    png = _png_bytes()

    resp = client.post(
        "/api/analyze",
        data={"scan_mode": "identity"},
        files={
            "document": ("doc.png", png, "image/png"),
            "selfie": ("bad.txt", b"not-an-image", "text/plain"),
        },
    )
    assert resp.status_code == 415
    _assert_only_preexisting(uploads, results)


def test_cv2_imwrite_failure_cleans_artifacts(env, monkeypatch):
    client, uploads, results = env
    png = _png_bytes()

    monkeypatch.setattr(main.cv2, "imwrite", lambda *_args, **_kw: False)

    resp = client.post(
        "/api/analyze",
        data={"scan_mode": "integrity"},
        files={"document": ("doc.png", png, "image/png")},
    )
    assert resp.status_code == 500
    _assert_only_preexisting(uploads, results)


def test_atomic_json_publish_failure_leaves_no_partial_json(env, monkeypatch):
    client, uploads, results = env
    png = _png_bytes()

    def fail_replace(_src, _dst):
        raise OSError("disk full during os.replace")

    monkeypatch.setattr(main.os, "replace", fail_replace)

    resp = client.post(
        "/api/analyze",
        data={"scan_mode": "integrity"},
        files={"document": ("doc.png", png, "image/png")},
    )
    assert resp.status_code == 500
    assert resp.json()["error_code"] == "INTERNAL_ERROR"
    _assert_only_preexisting(uploads, results)


@pytest.mark.parametrize(
    ("endpoint", "patch_target"),
    [
        ("/api/ocr", "extract_fields"),
        ("/api/tampering", "analyze_tampering"),
    ],
)
def test_single_purpose_route_failure_cleans_upload(env, monkeypatch, endpoint, patch_target):
    client, uploads, results = env
    png = _png_bytes()

    def boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(main, patch_target, boom)

    resp = client.post(endpoint, files={"document": ("doc.png", png, "image/png")})
    assert resp.status_code == 500
    _assert_only_preexisting(uploads, results)


def test_face_match_selfie_failure_cleans_document(env):
    client, uploads, results = env
    png = _png_bytes()

    resp = client.post(
        "/api/face-match",
        files={
            "document": ("doc.png", png, "image/png"),
            "selfie": ("bad.png", b"not-a-valid-png", "image/png"),
        },
    )
    assert resp.status_code == 415
    _assert_only_preexisting(uploads, results)


def test_cleanup_failure_is_logged_without_leaking_or_masking_error(env, monkeypatch, caplog):
    client, _uploads, _results = env
    png = _png_bytes()

    def boom(**_kw):
        raise RuntimeError("pipeline error")

    def bad_unlink(self, missing_ok=False):
        raise PermissionError("SECRET_UNLINK_PATH_LEAK")

    monkeypatch.setattr(main, "assess_risk", boom)
    monkeypatch.setattr(Path, "unlink", bad_unlink)

    with caplog.at_level(logging.WARNING):
        resp = client.post(
            "/api/analyze",
            data={"scan_mode": "integrity"},
            files={"document": ("doc.png", png, "image/png")},
        )

    assert resp.status_code == 500
    assert resp.json()["error_code"] == "INTERNAL_ERROR"
    assert "SECRET_UNLINK_PATH_LEAK" not in resp.text
    assert "Failed to remove artifact" in caplog.text
