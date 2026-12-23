"""Optional API-key protection (issue #34)."""

from __future__ import annotations

import logging
import sys
import types

import pytest
from fastapi.testclient import TestClient

from backend.core import auth, config
from backend.core.errors import ErrorCode
from backend.main import app

SECRET = "test-secret-key-1234567890"


@pytest.fixture()
def client():
    with TestClient(app) as client:
        yield client


def _stub_analysis(monkeypatch, tmp_path):
    from backend import main

    monkeypatch.setattr(main, "RESULTS", tmp_path)
    monkeypatch.setattr(main, "UPLOADS", tmp_path)

    async def fake_save_image(file):
        path = tmp_path / f"upload-{file.filename}"
        path.write_bytes(b"image")
        return path

    monkeypatch.setattr(main, "save_image", fake_save_image)
    monkeypatch.setattr(main.cv2, "imread", lambda path: object())
    monkeypatch.setattr(main.cv2, "imwrite", lambda path, image: True)
    monkeypatch.setattr(main, "preprocess", lambda image: image)
    monkeypatch.setattr(main, "extract_fields", lambda path: {"status": "ok", "fields": {}})
    monkeypatch.setattr(main, "validate", lambda ocr: {})
    monkeypatch.setattr(main, "analyze_tampering", lambda image: ({"prediction": "REAL"}, image))
    monkeypatch.setattr(
        main,
        "assess_risk",
        lambda **kw: {
            "risk_level": "LOW",
            "risk_score": 5,
            "reasons": [],
            "signals": {
                "tampering": "REAL",
                "identity": "NOT_CHECKED",
                "deepfake": "NOT_CHECKED",
            },
        },
    )
    deepfake = types.ModuleType("backend.services.deepfake_service")
    deepfake.analyze_deepfake = lambda image: {"status": "unavailable", "prediction": "MODEL UNAVAILABLE"}
    monkeypatch.setitem(sys.modules, "backend.services.deepfake_service", deepfake)
    return tmp_path


def _post_analyze(client, headers=None):
    return client.post(
        "/api/analyze",
        files={"document": ("doc.png", b"fake-png-bytes", "image/png")},
        headers=headers or {},
    )


def test_parse_api_key_blank_is_disabled():
    assert config.parse_api_key(None) is None
    assert config.parse_api_key("") is None
    assert config.parse_api_key("   ") is None
    assert config.parse_api_key("  abc  ") == "abc"


def test_local_mode_without_key_is_unchanged(client, monkeypatch, tmp_path):
    _stub_analysis(monkeypatch, tmp_path)
    monkeypatch.setattr(config, "API_KEY", None)

    response = _post_analyze(client)
    assert response.status_code == 200
    result_id = response.json()["id"]
    assert client.get(f"/api/result/{result_id}").status_code == 200


def test_protected_analyze_requires_key(client, monkeypatch, tmp_path, caplog):
    _stub_analysis(monkeypatch, tmp_path)
    monkeypatch.setattr(config, "API_KEY", SECRET)

    with caplog.at_level(logging.DEBUG):
        missing = _post_analyze(client)
        wrong = _post_analyze(client, {"X-API-Key": "wrong-key"})
        correct = _post_analyze(client, {"X-API-Key": SECRET})

    assert missing.status_code == 401
    assert missing.json()["detail"] == auth.INVALID_KEY_MESSAGE
    assert wrong.status_code == 401
    assert wrong.json()["detail"] == auth.INVALID_KEY_MESSAGE
    assert correct.status_code == 200

    assert SECRET not in caplog.text
    for response in (missing, wrong, correct):
        assert SECRET not in response.text


def test_result_and_file_routes_require_key(client, monkeypatch, tmp_path):
    _stub_analysis(monkeypatch, tmp_path)
    monkeypatch.setattr(config, "API_KEY", SECRET)
    (tmp_path / "stored.png").write_bytes(b"stored-image")
    (tmp_path / "upload.png").write_bytes(b"upload-image")

    analyze = _post_analyze(client, {"X-API-Key": SECRET})
    assert analyze.status_code == 200
    result_id = analyze.json()["id"]
    stored_result = (tmp_path / f"{result_id}.json").read_text(encoding="utf-8")
    assert SECRET not in stored_result

    routes = [
        f"/api/result/{result_id}",
        "/api/files/stored.png",
        "/api/upload/upload.png",
    ]
    for route in routes:
        missing = client.get(route)
        wrong = client.get(route, headers={"X-API-Key": "wrong"})
        correct = client.get(route, headers={"X-API-Key": SECRET})
        assert missing.status_code == 401, route
        assert wrong.status_code == 401, route
        assert correct.status_code == 200, route
        assert SECRET not in correct.text


def test_exempt_routes_stay_open(client, monkeypatch):
    monkeypatch.setattr(config, "API_KEY", SECRET)
    for route in ("/", "/api/health", "/docs", "/redoc", "/openapi.json"):
        response = client.get(route)
        assert response.status_code == 200, route
    assert client.get("/static/js/app.js").status_code == 200
    assert client.get("/demo/demo_real_01.png").status_code == 200


def test_compare_digest_is_used(client, monkeypatch):
    monkeypatch.setattr(config, "API_KEY", SECRET)
    seen = []
    real_compare = auth.hmac.compare_digest

    def spy(left, right):
        seen.append((left, right))
        return real_compare(left, right)

    monkeypatch.setattr(auth.hmac, "compare_digest", spy)
    response = client.post("/api/train/evaluate", headers={"X-API-Key": SECRET})
    assert response.status_code == 200
    assert seen == [(SECRET.encode("utf-8"), SECRET.encode("utf-8"))]


def test_openapi_documents_api_key_header(client):
    schema = client.get("/openapi.json").json()
    schemes = schema["components"]["securitySchemes"]
    assert schemes["APIKeyHeader"]["name"] == "X-API-Key"
    assert schemes["APIKeyHeader"]["in"] == "header"
    assert schema["paths"]["/api/analyze"]["post"]["security"] == [{"APIKeyHeader": []}]


def test_dashboard_sends_header_and_handles_401():
    from pathlib import Path

    app_js = Path("frontend/js/app.js").read_text(encoding="utf-8")
    helpers_js = Path("frontend/js/helpers.js").read_text(encoding="utf-8")
    assert "window.PRAHARI_API_KEY" in app_js
    assert "X-API-Key" in app_js
    assert "401:" in helpers_js
    assert "headers: authHeaders()" in app_js
