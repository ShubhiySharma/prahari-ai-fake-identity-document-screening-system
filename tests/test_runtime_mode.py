"""Runtime settings: DEMO_MODE (issue #5) and MAX_UPLOAD_MB (issue #32)."""
import os
import subprocess
import sys
import types

import pytest

from backend.core import config


@pytest.mark.parametrize("value", ["true", "True", "1", "yes", "on", " true "])
def test_parse_demo_mode_true_values(value):
    assert config.parse_demo_mode(value) is True


@pytest.mark.parametrize("value", ["false", "False", "0", "no", "off"])
def test_parse_demo_mode_false_values(value):
    assert config.parse_demo_mode(value) is False


@pytest.mark.parametrize("value", [None, "", "  "])
def test_parse_demo_mode_defaults_to_demo(value):
    # Unset must never silently claim model output.
    assert config.parse_demo_mode(value) is True


@pytest.mark.parametrize("value", ["ture", "demo", "2", "enabled"])
def test_parse_demo_mode_rejects_garbage(value):
    with pytest.raises(ValueError, match="DEMO_MODE"):
        config.parse_demo_mode(value)


@pytest.mark.parametrize(
    "value,expected", [(None, 10), ("1", 1), ("10", 10), (" 25 ", 25), ("100", 100)]
)
def test_parse_max_upload_mb_accepts_range_and_default(value, expected):
    assert config.parse_max_upload_mb(value) == expected


@pytest.mark.parametrize("value", ["", "  ", "0", "-1", "101", "5000", "abc", "1.5", "10MB"])
def test_parse_max_upload_mb_rejects_bad_values(value):
    with pytest.raises(ValueError, match="MAX_UPLOAD_MB must be a whole number from 1 to 100"):
        config.parse_max_upload_mb(value)


@pytest.mark.parametrize("value,starts", [("3", True), ("0", False), ("", False)])
def test_max_upload_mb_is_checked_at_startup(tmp_path, value, starts):
    result = subprocess.run(
        [sys.executable, "-c", "from backend.core import config; print(config.MAX_UPLOAD_BYTES)"],
        cwd=config.ROOT,
        env={**os.environ, "MAX_UPLOAD_MB": value, "DATA_DIR": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=60,
    )
    if starts:
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == str(3 * 1024 * 1024)
    else:
        assert result.returncode != 0
        assert "ValueError: MAX_UPLOAD_MB must be" in result.stderr


def test_runtime_mode_both_values(monkeypatch):
    monkeypatch.setattr(config, "DEMO_MODE", True)
    assert config.runtime_mode() == "DEMO"
    monkeypatch.setattr(config, "DEMO_MODE", False)
    assert config.runtime_mode() == "AI MODEL"
    assert config.runtime_mode(True) == "DEMO"
    assert config.runtime_mode(False) == "AI MODEL"


def test_engine_availability_reports_without_loading(monkeypatch):
    seen = []

    def fake_find_spec(name):
        seen.append(name)
        return object() if name == "rapidocr_onnxruntime" else None

    monkeypatch.setattr(config.importlib.util, "find_spec", fake_find_spec)
    availability = config.engine_availability()
    assert set(availability) == {"ocr", "face_model"}
    assert availability["ocr"] is True
    assert seen == ["rapidocr_onnxruntime", "easyocr", "insightface"]


@pytest.fixture
def runtime_client(monkeypatch):
    # backend.main needs cv2 at import time; stub it when the optional
    # OpenCV install is absent so these mode tests still run anywhere.
    if "cv2" not in sys.modules:
        try:
            import cv2  # noqa: F401
        except ImportError:
            stub = types.ModuleType("cv2")
            stub.imread = lambda path: object()
            stub.imwrite = lambda path, image: True
            sys.modules["cv2"] = stub
    from fastapi.testclient import TestClient
    from backend import main

    with TestClient(main.app) as client:
        yield client, main


@pytest.mark.parametrize("demo,expected", [(True, "DEMO"), (False, "AI MODEL")])
def test_health_mode_follows_config(runtime_client, monkeypatch, demo, expected):
    client, _ = runtime_client
    monkeypatch.setattr(config, "DEMO_MODE", demo)
    body = client.get("/api/health").json()
    assert body["mode"] == expected
    assert set(body["engines"]) == {"ocr", "face_model"}
    assert all(isinstance(v, bool) for v in body["engines"].values())


def test_health_reports_the_enforced_upload_limit(runtime_client, monkeypatch):
    client, main = runtime_client
    monkeypatch.setattr(main, "MAX_UPLOAD_BYTES", 2 * 1024 * 1024)
    body = client.get("/api/health").json()
    assert {"status", "mode", "message", "engines"} <= body.keys()
    assert body["max_upload_bytes"] == 2 * 1024 * 1024
    response = client.post(
        "/api/ocr",
        files={"document": ("doc.png", b"x" * (body["max_upload_bytes"] + 1), "image/png")},
    )
    assert response.status_code == 413
    assert response.json()["detail"] == "Image must be between 1 byte and 2 MB."


@pytest.mark.parametrize("demo,expected", [(True, "DEMO"), (False, "AI MODEL")])
def test_analyze_mode_follows_config(runtime_client, monkeypatch, demo, expected):
    client, main = runtime_client
    monkeypatch.setattr(config, "DEMO_MODE", demo)
    # Keep the pipeline out of it: this test is about the mode label.
    monkeypatch.setattr(main.cv2, "imread", lambda path: object())
    monkeypatch.setattr(main.cv2, "imwrite", lambda path, image: True)
    monkeypatch.setattr(main, "preprocess", lambda image: image)
    monkeypatch.setattr(main, "extract_fields", lambda path: {"status": "unavailable", "fields": {}})
    monkeypatch.setattr(main, "validate", lambda ocr: {})
    monkeypatch.setattr(main, "analyze_tampering", lambda image: ({}, image))
    monkeypatch.setattr(main, "assess_risk", lambda **kw: {"risk_level": "LOW", "risk_score": 0, "reasons": []})
    deepfake = types.ModuleType("backend.services.deepfake_service")
    deepfake.analyze_deepfake = lambda image: {"status": "unavailable"}
    monkeypatch.setitem(sys.modules, "backend.services.deepfake_service", deepfake)

    from io import BytesIO
    from PIL import Image
    buffer = BytesIO()
    Image.new("RGB", (8, 8), (255, 255, 255)).save(buffer, format="PNG")
    response = client.post(
        "/api/analyze",
        files={"document": ("doc.png", buffer.getvalue(), "image/png")},
    )
    assert response.status_code == 200
    assert response.json()["mode"] == expected
