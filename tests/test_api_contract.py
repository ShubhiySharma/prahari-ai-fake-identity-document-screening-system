import json

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.core import config
from backend.schemas.results import AnalysisResponse


def _png_bytes():
    image = np.full((32, 32, 3), 127, dtype=np.uint8)
    encoded, payload = cv2.imencode(".png", image)
    assert encoded
    return payload.tobytes()


def _analysis_response():
    return AnalysisResponse(
        id="contract-test",
        mode="DEMO",
        screening_risk="LOW",
        risk_score=5,
        reasons=[],
        ocr={"status": "ok", "fields": {}},
        barcode={"status": "not_detected"},
        validation={"status": "PASS", "checks": [], "reasons": []},
        tampering={"status": "CHECKED", "prediction": "REAL"},
        deepfake={"status": "MODEL_UNAVAILABLE", "prediction": "MODEL UNAVAILABLE"},
        images={
            "original": "/api/upload/original.png",
            "processed": "/api/files/processed.jpg",
            "heatmap": "/api/files/heatmap.jpg",
        },
        disclaimer="Test result.",
    )


@pytest.fixture
def client(monkeypatch, tmp_path):
    uploads = tmp_path / "uploads"
    results = tmp_path / "results"
    uploads.mkdir()
    results.mkdir()
    monkeypatch.setattr(config, "API_KEY", None)
    monkeypatch.setattr(main, "UPLOADS", uploads)
    monkeypatch.setattr(main, "RESULTS", results)

    async def inline_analysis(_app, function, *args):
        return function(*args)

    monkeypatch.setattr(main, "run_analysis", inline_analysis)
    with TestClient(main.app) as test_client:
        yield test_client


def _image_file(payload=None, content_type="image/png"):
    return ("generated.png", _png_bytes() if payload is None else payload, content_type)


def _assert_keys_and_types(payload, expected):
    assert isinstance(payload, dict)
    for key, expected_type in expected.items():
        assert key in payload, f"Missing required key: {key}"
        assert type(payload[key]) is expected_type, (
            f"{key} must be {expected_type.__name__}, "
            f"got {type(payload[key]).__name__}"
        )


def test_image_endpoints_return_expected_contracts(client, monkeypatch):
    unavailable = {
        "status": "MODEL_UNAVAILABLE",
        "prediction": "MODEL UNAVAILABLE",
        "error_code": "DEEPFAKE_MODEL_UNAVAILABLE",
    }
    monkeypatch.setattr(main, "analyze_sync", lambda *_args: _analysis_response())
    monkeypatch.setattr(main, "extract_fields", lambda _path: {"status": "ok", "fields": {"name": "TEST"}})
    monkeypatch.setattr(main, "tampering_sync", lambda _path: {"status": "CHECKED", "prediction": "REAL"})
    monkeypatch.setattr(main, "deepfake_sync", lambda _path: unavailable)
    monkeypatch.setattr(main, "identity_sync", lambda *_paths: {"status": "NO_FACE_DETECTED"})

    document = _image_file()
    selfie = _image_file()
    cases = (
        (
            "/api/analyze",
            {"document": document},
            {
                "id": str,
                "mode": str,
                "screening_risk": str,
                "risk_score": int,
                "reasons": list,
                "ocr": dict,
                "validation": dict,
                "tampering": dict,
                "deepfake": dict,
                "images": dict,
                "disclaimer": str,
            },
        ),
        (
            "/api/ocr",
            {"document": document},
            {"status": str, "fields": dict},
        ),
        (
            "/api/tampering",
            {"document": document},
            {"status": str, "prediction": str},
        ),
        (
            "/api/deepfake",
            {"document": document},
            {
                "status": str,
                "prediction": str,
                "error_code": str,
            },
        ),
        (
            "/api/face-match",
            {"document": document, "selfie": selfie},
            {"status": str},
        ),
        (
            "/api/v2/verify-identity",
            {"document": document, "selfie": selfie},
            {"status": str},
        ),
    )
    for route, files, expected in cases:
        response = client.post(route, files=files)
        assert response.status_code == 200, route
        payload = response.json()
        _assert_keys_and_types(payload, expected)

        if route == "/api/analyze":
            assert payload["id"] == "contract-test"
        elif route == "/api/ocr":
            assert payload["fields"] == {"name": "TEST"}
        elif route == "/api/tampering":
            assert payload["prediction"] == "REAL"
        elif route == "/api/deepfake":
            assert payload["error_code"] == "DEEPFAKE_MODEL_UNAVAILABLE"


@pytest.mark.parametrize(
    "route,fields",
    [
        ("/api/analyze", ("document",)),
        ("/api/ocr", ("document",)),
        ("/api/tampering", ("document",)),
        ("/api/deepfake", ("document",)),
        ("/api/face-match", ("document", "selfie")),
        ("/api/v2/verify-identity", ("document", "selfie")),
    ],
)
def test_image_endpoints_reject_unreadable_images(client, route, fields):
    files = {field: _image_file(b"not an image") for field in fields}
    response = client.post(route, files=files)
    assert response.status_code == 415
    assert response.json()["detail"] == "File content does not match the declared image type."


def test_upload_size_and_content_type_errors_are_stable(client, monkeypatch):
    monkeypatch.setattr(main, "MAX_UPLOAD_BYTES", 1024 * 1024)

    oversized = client.post(
        "/api/ocr",
        files={"document": _image_file(b"x" * (main.MAX_UPLOAD_BYTES + 1))},
    )
    assert oversized.status_code == 413
    assert oversized.json()["detail"] == "Image must be between 1 byte and 1 MB."

    wrong_type = client.post(
        "/api/ocr",
        files={"document": _image_file(b"not an image", "text/plain")},
    )
    assert wrong_type.status_code == 415
    assert wrong_type.json()["detail"] == "Upload a PNG, JPEG, or WebP image."


def test_result_endpoint_returns_stored_json_or_stable_404(client, tmp_path):
    result = _analysis_response().model_dump()
    (tmp_path / "results" / "known-result.json").write_text(
        json.dumps(result), encoding="utf-8"
    )

    known = client.get("/api/result/known-result")
    assert known.status_code == 200
    assert known.json() == result

    unknown = client.get("/api/result/unknown-result")
    assert unknown.status_code == 404
    assert unknown.json()["detail"] == "Analysis result not found."

    (tmp_path / "outside.json").write_text(json.dumps(result), encoding="utf-8")
    for path in ("..%2Foutside", "..%5Coutside"):
        traversal = client.get(f"/api/result/{path}")
        assert traversal.status_code == 404


@pytest.mark.parametrize(
    "route,filename,error_message",
    [
        ("/api/files", "result.png", "Result image not found."),
        ("/api/upload", "upload.png", "Upload not found."),
    ],
)
def test_file_endpoints_serve_known_files_and_reject_unknown_or_traversal(
    client, tmp_path, route, filename, error_message
):
    directory = tmp_path / ("results" if route == "/api/files" else "uploads")
    (directory / filename).write_bytes(b"known file")
    (tmp_path / "outside.png").write_bytes(b"must not be served")

    known = client.get(f"{route}/{filename}")
    assert known.status_code == 200
    assert known.content == b"known file"

    missing = client.get(f"{route}/missing.png")
    assert missing.status_code == 404
    assert missing.json()["detail"] == error_message

    for path in ("..%2Foutside.png", "..%5Coutside.png"):
        traversal = client.get(f"{route}/{path}")
        assert traversal.status_code == 404


def test_health_and_evaluation_endpoints_return_expected_shapes(client):
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert {"mode", "message", "engines"} <= health.json().keys()

    evaluation = client.post("/api/train/evaluate")
    assert evaluation.status_code == 200
    assert evaluation.json() == {
        "status": "baseline only",
        "message": "Run scripts/evaluate.py after generating data and training model weights. No metrics are fabricated by this API.",
    }


def test_protected_evaluation_route_rejects_missing_api_key(client, monkeypatch):
    monkeypatch.setattr(config, "API_KEY", "contract-test-api-key")

    response = client.post("/api/train/evaluate")
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid or missing API key."
