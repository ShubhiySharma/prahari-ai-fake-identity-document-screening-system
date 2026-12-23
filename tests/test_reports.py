"""Screening report generation (JSON and PDF) from stored backend results."""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend import main
from backend.core import config
from backend.main import app
from backend.services import reports


def _result():
    return {
        "id": "report-test-12345678",
        "created_at": "2026-12-23T12:00:00+00:00",
        "mode": "DEMO",
        "scan_mode": "full",
        "screening_risk": "MEDIUM",
        "risk_score": 45,
        "reasons": ["Document tampering classifier detected probable manipulation."],
        "requires_manual_review": True,
        "summary_explanation": "Screening score of 45/100 indicates elevated risk.",
        "recommended_action": "Manual review required.",
        "ocr": {
            "status": "ok",
            "raw_text": "SECRET OCR TEXT SHOULD NOT BE COPIED",
            "fields": {
                "name": {"value": "SYNTHETIC SPECIMEN", "confidence": 0.9},
                "id_number": {"value": "SPEC-1234", "confidence": 0.88},
            },
            "boxes": [{"text": "SYNTHETIC SPECIMEN"}],
            "mrz": {"detected": False, "format": None, "status": "NOT_DETECTED", "checks": []},
        },
        "barcode": {
            "detected": True,
            "status": "match",
            "symbology": "QR",
            "raw_value": "SECRET-BARCODE-PAYLOAD",
            "matches_ocr_id": True,
        },
        "validation": {
            "status": "WARNING",
            "checks": [{"rule": "Name present", "status": "PASS"}],
            "reasons": ["Review manually."],
        },
        "tampering": {
            "status": "CHECKED",
            "prediction": "TAMPERED",
            "mode": "DEMO HEURISTIC",
            "tamper_probability": 0.52,
            "suspicious_regions": [
                {"rank": 1, "x": 12, "y": 24, "width": 32, "height": 16, "strength": 0.7}
            ],
        },
        "deepfake": {"status": "NOT_CHECKED", "prediction": "NOT CHECKED", "face_count": 0},
        "face_match": None,
        "evidence_breakdown": {
            "identity": {"contribution_points": 0, "explanation": "Not requested."},
            "tampering": {"contribution_points": 40, "explanation": "Tampering signal."},
            "deepfake": {"contribution_points": 0, "explanation": "Not checked."},
            "validation": {"contribution_points": 5, "explanation": "Validation warning."},
        },
        "images": {
            "original": "/api/upload/report-original.png",
            "processed": "/api/files/report-processed.jpg",
            "heatmap": "/api/files/report-heatmap.jpg",
        },
        "disclaimer": "Prototype screening cue, not government verification.",
    }


@pytest.fixture()
def report_env(tmp_path, monkeypatch):
    results = tmp_path / "results"
    uploads = tmp_path / "uploads"
    results.mkdir()
    uploads.mkdir()
    monkeypatch.setattr(main, "RESULTS", results)
    monkeypatch.setattr(main, "UPLOADS", uploads)
    monkeypatch.setattr(config, "API_KEY", None)
    stored = _result()
    (results / f"{stored['id']}.json").write_text(json.dumps(stored), encoding="utf-8")
    Image.new("RGB", (80, 50), (200, 190, 180)).save(uploads / "report-original.png")
    Image.new("RGB", (80, 50), (180, 190, 200)).save(results / "report-processed.jpg")
    Image.new("RGB", (80, 50), (100, 120, 220)).save(results / "report-heatmap.jpg")
    with TestClient(app) as client:
        yield client, stored


def test_build_report_contains_required_sections_and_no_raw_payloads(report_env):
    _client, stored = report_env
    report = reports.build_report(stored)
    assert report["screening_id"] == stored["id"]
    assert report["created_at"] == stored["created_at"]
    assert report["runtime_mode"] == "DEMO"
    assert report["scan_mode"] == "full"
    assert report["risk_assessment"]["level"] == "MEDIUM"
    assert report["risk_assessment"]["requires_manual_review"] is True
    assert report["checks"]["ocr"]["field_count"] == 2
    assert report["checks"]["tampering"]["suspicious_regions"]
    assert report["forensic_images"]
    assert report["limitations"] and report["disclaimer"]
    dumped = json.dumps(report)
    assert "raw_text" not in dumped
    assert "SECRET OCR TEXT" not in dumped
    assert "SECRET-BARCODE-PAYLOAD" not in dumped


def test_report_json_endpoint_is_downloadable(report_env):
    client, stored = report_env
    response = client.get(f"/api/report/{stored['id']}?format=json")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert "attachment" in response.headers["content-disposition"]
    payload = response.json()
    assert payload["screening_id"] == stored["id"]
    assert payload["checks"]["validation"]["status"] == "WARNING"
    available = {item["kind"]: item["available"] for item in payload["forensic_images"]}
    assert available == {"original": True, "processed": True, "heatmap": True}


def test_report_pdf_endpoint_returns_pdf_with_images(report_env):
    client, stored = report_env
    response = client.get(f"/api/report/{stored['id']}?format=pdf")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert "attachment" in response.headers["content-disposition"]
    data = response.content
    assert data.startswith(b"%PDF-1.4")
    assert b"/Type /Catalog" in data
    assert b"/Subtype /Image" in data
    assert stored["id"].encode() in data
    assert b"Human" in data or b"Limitations" in data


def test_report_pdf_survives_missing_image_files(report_env):
    client, stored = report_env
    for name in ("report-original.png", "report-processed.jpg", "report-heatmap.jpg"):
        for directory in (main.UPLOADS, main.RESULTS):
            (directory / name).unlink(missing_ok=True)
    response = client.get(f"/api/report/{stored['id']}?format=pdf")
    assert response.status_code == 200
    assert response.content.startswith(b"%PDF-1.4")
    json_response = client.get(f"/api/report/{stored['id']}?format=json")
    assert all(not item["available"] for item in json_response.json()["forensic_images"])


def test_report_rejects_unknown_id_and_format(report_env):
    client, stored = report_env
    assert client.get("/api/report/does-not-exist?format=json").status_code == 404
    assert client.get(f"/api/report/{stored['id']}?format=docx").status_code == 422


def test_report_requires_api_key_when_configured(report_env, monkeypatch):
    client, stored = report_env
    monkeypatch.setattr(config, "API_KEY", "report-test-secret-key")
    assert client.get(f"/api/report/{stored['id']}?format=json").status_code == 401
    ok = client.get(
        f"/api/report/{stored['id']}?format=json",
        headers={"X-API-Key": "report-test-secret-key"},
    )
    assert ok.status_code == 200


def test_render_pdf_is_valid_without_images():
    report = reports.build_report(_result(), available_images={})
    pdf = reports.render_pdf(report, {})
    assert pdf.startswith(b"%PDF-1.4")
    assert b"startxref" in pdf
    assert pdf.rstrip().endswith(b"%%EOF")
