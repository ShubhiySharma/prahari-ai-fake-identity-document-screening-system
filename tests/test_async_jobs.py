"""Asynchronous screening jobs: progress, idempotency, failure and recovery."""

from __future__ import annotations

import threading
import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.core import config
from backend.schemas.results import AnalysisResponse
from backend.services.screening_jobs import JobStore, ScreeningCancelled


def _png_bytes() -> bytes:
    ok, encoded = cv2.imencode(".png", np.zeros((16, 16, 3), dtype=np.uint8))
    assert ok
    return encoded.tobytes()


def _result_model(result_id: str, scan_mode: str = "quick") -> AnalysisResponse:
    return AnalysisResponse(
        id=result_id,
        mode="DEMO",
        scan_mode=scan_mode,
        screening_risk="LOW",
        risk_score=5,
        reasons=[],
        ocr={"status": "ok", "fields": {}},
        barcode={"status": "skipped"},
        validation={"status": "PASS", "checks": [], "reasons": []},
        tampering={"status": "CHECKED", "prediction": "REAL"},
        deepfake={"status": "NOT_CHECKED", "prediction": "NOT CHECKED"},
        images={
            "original": "/api/upload/doc.png",
            "processed": "/api/files/processed.jpg",
            "heatmap": "/api/files/heatmap.jpg",
        },
        disclaimer="Test result.",
    )


def _write_result(results_dir, result: AnalysisResponse) -> None:
    (results_dir / f"{result.id}.json").write_text(
        result.model_dump_json(indent=2), encoding="utf-8"
    )


def _wait_for_status(client, job_id, statuses, timeout=5.0):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        response = client.get(f"/api/screening/jobs/{job_id}")
        assert response.status_code == 200
        last = response.json()
        if last["status"] in statuses:
            return last
        time.sleep(0.02)
    raise AssertionError(f"Job {job_id} did not reach {statuses}; last={last}")


@pytest.fixture()
def client(monkeypatch, tmp_path):
    uploads = tmp_path / "uploads"
    results = tmp_path / "results"
    uploads.mkdir()
    results.mkdir()
    monkeypatch.setattr(main, "UPLOADS", uploads)
    monkeypatch.setattr(main, "RESULTS", results)
    monkeypatch.setattr(main, "job_store", JobStore(tmp_path / "jobs"))
    monkeypatch.setattr(config, "API_KEY", None)
    with TestClient(main.app) as test_client:
        yield test_client, results


def _post_job(client, *, scan_mode="quick", key=None, selfie=False):
    files = {"document": ("doc.png", _png_bytes(), "image/png")}
    if selfie:
        files["selfie"] = ("selfie.png", _png_bytes(), "image/png")
    headers = {"Idempotency-Key": key} if key else {}
    return client.post(
        "/api/screening/jobs",
        files=files,
        data={"scan_mode": scan_mode},
        headers=headers,
    )


def test_job_returns_202_tracks_real_stage_and_returns_saved_result(
    client, monkeypatch
):
    test_client, results = client
    started = threading.Event()
    release = threading.Event()
    seen_stages = []

    def fake_analyze(original, selfie, scan_mode, progress=None, cancel=None):
        progress("preprocessing")
        progress("ocr")
        seen_stages.extend(["preprocessing", "ocr"])
        started.set()
        assert release.wait(3)
        if cancel and cancel():
            raise ScreeningCancelled()
        for stage in ("validation", "tampering", "risk_assessment", "saving_result"):
            progress(stage)
            seen_stages.append(stage)
        result = _result_model("job-result-1", scan_mode)
        _write_result(results, result)
        return result

    monkeypatch.setattr(main, "analyze_sync", fake_analyze)
    response = _post_job(test_client, key="job-key-1")
    assert response.status_code == 202
    accepted = response.json()
    assert accepted["status"] == "queued"
    assert accepted["job_id"]
    assert accepted["stages"][0]["key"] == "queued"
    assert accepted["status_url"].endswith(accepted["job_id"])

    assert started.wait(3)
    running = test_client.get(f"/api/screening/jobs/{accepted['job_id']}").json()
    assert running["status"] == "running"
    assert running["stage"] == "ocr"
    assert running["stage_label"] == "Running OCR"
    not_ready = test_client.get(
        f"/api/screening/jobs/{accepted['job_id']}/result"
    )
    assert not_ready.status_code == 409

    release.set()
    completed = _wait_for_status(
        test_client, accepted["job_id"], {"completed", "failed"}
    )
    assert completed["status"] == "completed"
    assert completed["stage"] == "completed"
    assert completed["result_id"] == "job-result-1"
    assert seen_stages == [
        "preprocessing",
        "ocr",
        "validation",
        "tampering",
        "risk_assessment",
        "saving_result",
    ]
    result_response = test_client.get(
        f"/api/screening/jobs/{accepted['job_id']}/result"
    )
    assert result_response.status_code == 200
    assert result_response.json()["id"] == "job-result-1"


def test_duplicate_idempotency_key_prevents_duplicate_jobs(client, monkeypatch):
    test_client, results = client
    calls = []
    lock = threading.Lock()

    def fake_analyze(original, selfie, scan_mode, progress=None, cancel=None):
        with lock:
            calls.append(scan_mode)
            number = len(calls)
        progress("preprocessing")
        progress("saving_result")
        result = _result_model(f"idempotent-{number}", scan_mode)
        _write_result(results, result)
        return result

    monkeypatch.setattr(main, "analyze_sync", fake_analyze)
    first = _post_job(test_client, key="same-key")
    second = _post_job(test_client, key="same-key")
    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["job_id"] == second.json()["job_id"]

    completed = _wait_for_status(test_client, first.json()["job_id"], {"completed"})
    assert completed["status"] == "completed"
    third = _post_job(test_client, key="same-key")
    assert third.status_code == 202
    assert third.json()["job_id"] == first.json()["job_id"]
    assert calls == ["quick"]

    conflict = _post_job(test_client, scan_mode="full", key="same-key")
    assert conflict.status_code == 409
    assert "different screening mode" in conflict.json()["detail"]


def test_invalid_idempotency_key_is_rejected_before_upload(client):
    test_client, _ = client
    response = _post_job(test_client, key="bad key with spaces")
    assert response.status_code == 422
    assert "Idempotency-Key" in response.json()["detail"]


def test_job_failure_is_public_safe_and_never_returns_a_result(
    client, monkeypatch, caplog
):
    test_client, _ = client
    marker = "SECRET_MARKER_/private/model.bin"

    def fake_analyze(original, selfie, scan_mode, progress=None, cancel=None):
        progress("ocr")
        raise RuntimeError(marker)

    monkeypatch.setattr(main, "analyze_sync", fake_analyze)
    response = _post_job(test_client, key="fail-key")
    assert response.status_code == 202
    job_id = response.json()["job_id"]
    failed = _wait_for_status(test_client, job_id, {"failed", "completed"})
    assert failed["status"] == "failed"
    assert failed["error_code"] == "INTERNAL_ERROR"
    assert failed["message"] == "Something went wrong on the server."
    assert marker not in test_client.get(f"/api/screening/jobs/{job_id}").text
    assert marker in caplog.text
    result = test_client.get(f"/api/screening/jobs/{job_id}/result")
    assert result.status_code == 409
    assert "did not complete successfully" in result.json()["detail"]


def test_cancel_marks_job_cancelled_and_removes_result_endpoint(
    client, monkeypatch
):
    test_client, _ = client
    started = threading.Event()
    release = threading.Event()

    def fake_analyze(original, selfie, scan_mode, progress=None, cancel=None):
        progress("ocr")
        started.set()
        assert release.wait(3)
        if cancel and cancel():
            raise ScreeningCancelled()
        raise AssertionError("cancel was not observed")

    monkeypatch.setattr(main, "analyze_sync", fake_analyze)
    response = _post_job(test_client, key="cancel-key")
    job_id = response.json()["job_id"]
    assert started.wait(3)
    cancel_response = test_client.post(f"/api/screening/jobs/{job_id}/cancel")
    assert cancel_response.status_code == 200
    assert cancel_response.json()["status"] == "cancelling"
    assert cancel_response.json()["cancel_requested"] is True
    release.set()
    cancelled = _wait_for_status(test_client, job_id, {"cancelled"})
    assert cancelled["stage"] == "cancelled"
    assert cancelled["result_id"] is None
    result = test_client.get(f"/api/screening/jobs/{job_id}/result")
    assert result.status_code == 409


def test_cancel_queued_job_immediately(client, monkeypatch):
    test_client, _ = client
    job_store = main.job_store
    created = job_store.create("quick", has_selfie=False)
    response = test_client.post(f"/api/screening/jobs/{created['job_id']}/cancel")
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    assert response.json()["result_id"] is None


def test_job_store_marks_interrupted_jobs_failed_after_restart(tmp_path):
    directory = tmp_path / "jobs"
    store = JobStore(directory)
    created = store.create("quick", has_selfie=False)

    restarted = JobStore(directory)
    recovered = restarted.get(created["job_id"])
    assert recovered is not None
    assert recovered["status"] == "failed"
    assert recovered["error_code"] == "JOB_INTERRUPTED"
    assert "restarted" in recovered["message"]
    assert recovered["result_id"] is None


def test_screening_job_routes_require_api_key(client, monkeypatch):
    test_client, _ = client
    monkeypatch.setattr(config, "API_KEY", "test-secret-key-1234567890")
    job = main.job_store.create("quick", has_selfie=False)
    job_id = job["job_id"]
    assert _post_job(test_client).status_code == 401
    assert test_client.get(f"/api/screening/jobs/{job_id}").status_code == 401
    assert test_client.get(f"/api/screening/jobs/{job_id}/result").status_code == 401
    assert test_client.post(f"/api/screening/jobs/{job_id}/cancel").status_code == 401
    assert test_client.get("/api/screening/jobs/unknown").status_code == 401
    assert test_client.get("/api/health").status_code == 200


def test_sync_analyze_endpoint_is_preserved(client, monkeypatch):
    test_client, results = client

    def fake_analyze(original, selfie, scan_mode):
        result = _result_model("sync-result", scan_mode)
        _write_result(results, result)
        return result

    monkeypatch.setattr(main, "analyze_sync", fake_analyze)
    response = test_client.post(
        "/api/analyze",
        files={"document": ("doc.png", _png_bytes(), "image/png")},
        data={"scan_mode": "quick"},
    )
    assert response.status_code == 200
    assert response.json()["id"] == "sync-result"
