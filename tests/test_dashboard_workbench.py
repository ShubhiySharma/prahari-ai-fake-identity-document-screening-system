"""Source and asset checks for the guided screening workbench."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.main import app

ROOT = Path(__file__).resolve().parents[1]
INDEX = (ROOT / "frontend/index.html").read_text(encoding="utf-8")
APP_JS = (ROOT / "frontend/js/app.js").read_text(encoding="utf-8")
HELPERS_JS = (ROOT / "frontend/js/helpers.js").read_text(encoding="utf-8")
CSS = (ROOT / "frontend/css/style.css").read_text(encoding="utf-8")


def test_guided_steps_exist_in_order():
    labels = ["Upload", "Quality check", "Configure", "Run screening", "Explore findings", "Report"]
    positions = [INDEX.index(label) for label in labels]
    assert positions == sorted(positions)


def test_scan_modes_are_wired_to_backend_field():
    for mode in ("quick", "full", "identity", "integrity"):
        assert f"id: '{mode}'" in HELPERS_JS
    assert "scan_mode" in APP_JS
    assert "payload.append('scan_mode', mode.id)" in APP_JS
    assert "mode.requiresSelfie" in APP_JS
    assert "Identity Verification requires a reference face image" in APP_JS


def test_quality_check_is_browser_measurement_not_placeholder():
    assert "createImageBitmap" in APP_JS
    assert "getImageData" in APP_JS
    assert "analyzePixels" in APP_JS
    assert "This is not an OCR result" in HELPERS_JS
    assert "readabilityScore" in HELPERS_JS


def test_evidence_explorer_has_all_required_sections():
    for section_id in ("ocr", "mrz", "barcode", "tampering", "face", "overall"):
        assert f"id: '{section_id}'" in HELPERS_JS
    for status in ("PASS", "WARNING", "FAILED", "UNAVAILABLE", "UNKNOWN", "INCONCLUSIVE"):
        assert f"'{status}'" in HELPERS_JS
    assert "Limitations" in APP_JS
    assert "Recommended manual-review action" in APP_JS


def test_viewer_controls_and_region_mapping_exist():
    for control in (
        "viewer-compare",
        "viewer-overlay",
        "viewer-zoom-in",
        "viewer-zoom-out",
        "viewer-reset",
        "viewer-stage",
        "region-buttons",
    ):
        assert (
            f'id="{control}"' in INDEX
            or f'id="{control}"' in APP_JS
            or f"'{control}'" in APP_JS
        )
    assert "mapRegionToImage" in APP_JS
    assert "touch-action: none" in CSS


def test_history_uses_metadata_only_audit_endpoint():
    assert "/api/audit/runs" in APP_JS
    assert "/api/result/" in APP_JS
    assert "historyQuery" in APP_JS
    for field in ("history-search", "history-risk", "history-review", "history-from", "history-to"):
        assert f'id="{field}"' in INDEX
    # History rendering must not read OCR fields from audit rows.
    history_section = APP_JS.split("const renderHistoryRows", 1)[1].split("const loadHistory", 1)[0]
    assert "ocr" not in history_section.lower()
    assert "raw_text" not in history_section
    assert "images" not in history_section


def test_report_downloads_use_backend_and_keep_pdf_binary():
    assert "/api/report/" in APP_JS
    assert "format === 'pdf' && response.ok" in APP_JS
    assert "arrayBuffer()" in APP_JS
    assert "download-json-btn" in APP_JS
    assert "download-pdf-btn" in APP_JS
    assert "downloadReport('json')" in APP_JS
    assert "downloadReport('pdf')" in APP_JS


def test_deployment_config_still_targets_frontend_assets():
    wrangler = (ROOT / "wrangler.jsonc").read_text(encoding="utf-8")
    assert '"directory": "./frontend"' in wrangler
    assert INDEX.index('src="/js/helpers.js"') < INDEX.index('src="/js/app.js"')
    assert 'href="/css/style.css"' in INDEX
    for name in (
        "demo_real_01.png",
        "demo_real_02.png",
        "demo_text_tampered_01.png",
        "demo_photo_tampered_01.png",
        "demo_deepfake_01.png",
    ):
        assert (ROOT / "frontend" / "demo" / name).is_file()


def test_fastapi_serves_dashboard_css_js_and_demo_assets():
    with TestClient(app) as client:
        for route, content_type in (
            ("/", "text/html"),
            ("/css/style.css", "text/css"),
            ("/js/helpers.js", "javascript"),
            ("/js/app.js", "javascript"),
            ("/demo/demo_real_01.png", "image/png"),
            ("/static/js/app.js", "javascript"),
        ):
            response = client.get(route)
            assert response.status_code == 200, route
            assert content_type in response.headers["content-type"].lower(), route


def test_frontend_does_not_claim_fake_success():
    for phrase in (
        "System Ready",
        "AI Engine Active",
        "Identity match verified",
        "Verification Passed — standard automated processing may proceed.",
    ):
        assert phrase not in APP_JS
        assert phrase not in INDEX
    assert "Backend not reachable" in APP_JS
    assert "No result was invented or cached for this request." in APP_JS
