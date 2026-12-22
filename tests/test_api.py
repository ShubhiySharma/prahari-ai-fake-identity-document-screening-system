from fastapi.testclient import TestClient
import cv2
import numpy as np
import pytest

from backend import main
from backend.main import app
from backend.core import config
from backend.schemas.results import AnalysisResponse


def _generated_png():
    encoded, image = cv2.imencode(
        ".png", np.full((32, 32, 3), 127, dtype=np.uint8)
    )
    assert encoded
    return image.tobytes()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(config, "API_KEY", None)
    with TestClient(app) as client:
        yield client

def test_health(client):
    response=client.get('/api/health')
    assert response.status_code==200 and response.json()['mode']=='DEMO'
def test_rejects_non_image(client):
    response=client.post('/api/analyze',files={'document':('bad.txt',b'not an image','text/plain')})
    assert response.status_code==415

def test_deepfake_unavailable_without_insightface(client, monkeypatch, tmp_path):
    # Core-only install (no insightface): the deepfake endpoint must fail soft
    # with an explicit unavailable status instead of raising ModuleNotFoundError.
    import backend.services.identity_v2_service as identity_service
    monkeypatch.setattr(identity_service, "FaceAnalysis", None)
    monkeypatch.setattr(identity_service, "_app_instance", None)
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    monkeypatch.setattr(main, "UPLOADS", uploads)
    response = client.post(
        "/api/deepfake",
        files={"document": ("generated.png", _generated_png(), "image/png")},
    )
    assert response.status_code == 200
    assert response.json()['status'] == 'FACE_DETECTOR_ERROR'


def test_full_demo_analysis(client, monkeypatch, tmp_path):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    monkeypatch.setattr(main, "UPLOADS", uploads)
    monkeypatch.setattr(
        main,
        "analyze_sync",
        lambda *_args: AnalysisResponse(
            id="generated-test",
            mode="DEMO",
            screening_risk="LOW",
            risk_score=5,
            reasons=[],
            ocr={"status": "ok", "fields": {}},
            validation={"status": "PASS", "checks": [], "reasons": []},
            tampering={"status": "CHECKED", "prediction": "REAL"},
            deepfake={"status": "MODEL_UNAVAILABLE"},
            images={
                "original": "/api/upload/generated.png",
                "processed": "/api/files/processed.jpg",
                "heatmap": "/api/files/heatmap.jpg",
            },
            disclaimer="Test result.",
        ),
    )
    response = client.post(
        "/api/analyze",
        files={"document": ("generated.png", _generated_png(), "image/png")},
    )
    assert response.status_code == 200
    result = response.json()
    assert result['mode'] == 'DEMO'
    assert result['images']['heatmap']
