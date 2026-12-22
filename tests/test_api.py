from fastapi.testclient import TestClient
from backend.main import app
import pytest

@pytest.fixture
def client():
    with TestClient(app) as client:
        yield client

def test_health(client):
    response=client.get('/api/health')
    assert response.status_code==200 and response.json()['mode']=='DEMO'
def test_rejects_non_image(client):
    response=client.post('/api/analyze',files={'document':('bad.txt',b'not an image','text/plain')})
    assert response.status_code==415

def test_deepfake_unavailable_without_insightface(client, monkeypatch):
    # Core-only install (no insightface): the deepfake endpoint must fail soft
    # with an explicit unavailable status instead of raising ModuleNotFoundError.
    import backend.services.identity_v2_service as identity_service
    monkeypatch.setattr(identity_service, "FaceAnalysis", None)
    monkeypatch.setattr(identity_service, "_app_instance", None)
    from pathlib import Path
    source = Path("datasets/demo/demo_real_01.png")
    if not source.exists():
        return
    response = client.post('/api/deepfake', files={'document': (source.name, source.read_bytes(), 'image/png')})
    assert response.status_code == 200
    assert response.json()['status'] == 'FACE_DETECTOR_ERROR'

def test_full_demo_analysis(client):
    from pathlib import Path
    source = Path("datasets/demo/demo_real_01.png")
    if not source.exists():
        return
    response = client.post('/api/analyze', files={'document': (source.name, source.read_bytes(), 'image/png')})
    assert response.status_code == 200
    result = response.json()
    assert result['mode'] == 'DEMO'
    assert result['images']['heatmap']
