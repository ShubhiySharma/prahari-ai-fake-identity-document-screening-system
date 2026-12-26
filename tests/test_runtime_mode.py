"""DEMO_MODE must actually drive the reported mode (issue #5)."""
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
