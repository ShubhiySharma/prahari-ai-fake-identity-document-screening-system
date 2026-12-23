"""SQLite audit index for non-sensitive screening metadata (issue #39)."""

from __future__ import annotations

import json
import logging
import sqlite3
import sys
import types
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.core import config
from backend.main import app
from backend.services import audit_store

@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client


def _meta(result_id="run-1", **overrides):
    data = {
        "result_id": result_id,
        "created_at": "2026-12-21T10:00:00+00:00",
        "mode": "DEMO",
        "risk_level": "LOW",
        "risk_score": 12,
        "requires_manual_review": False,
        "tampering_status": "REAL",
        "identity_status": "MATCH",
        "deepfake_status": "CLEAR",
        "validation_status": "PASS",
        "error_code": None,
        "request_id": None,
    }
    data.update(overrides)
    return data


def test_init_db_is_idempotent(tmp_path):
    db = tmp_path / "nested" / "audit.sqlite"
    audit_store.init_db(db)
    audit_store.init_db(db)
    with sqlite3.connect(db) as connection:
        versions = connection.execute("SELECT version FROM audit_schema_version").fetchall()
    assert versions == [(audit_store.SCHEMA_VERSION,)]


def test_record_and_list_newest_first_with_pagination(tmp_path):
    db = tmp_path / "audit.sqlite"
    audit_store.init_db(db)
    audit_store.record_run(_meta("old", created_at="2026-12-21T08:00:00+00:00"), db)
    audit_store.record_run(_meta("middle", created_at="2026-12-21T09:00:00+00:00"), db)
    audit_store.record_run(
        _meta("new", created_at="2026-12-21T10:00:00+00:00", requires_manual_review=True), db
    )

    first_page = audit_store.list_runs(limit=2, offset=0, db_path=db)
    assert first_page["total"] == 3
    assert [item["result_id"] for item in first_page["items"]] == ["new", "middle"]
    assert first_page["items"][0]["requires_manual_review"] is True

    second_page = audit_store.list_runs(limit=2, offset=2, db_path=db)
    assert [item["result_id"] for item in second_page["items"]] == ["old"]

    # Re-recording the same result ID does not create a duplicate row.
    audit_store.record_run(_meta("new"), db)
    assert audit_store.list_runs(db_path=db)["total"] == 3


@pytest.mark.parametrize("limit,offset", [(0, 0), (201, 0), (-1, 0), (50, -1), (True, 0)])
def test_list_runs_rejects_invalid_pagination(tmp_path, limit, offset):
    with pytest.raises(ValueError):
        audit_store.list_runs(limit=limit, offset=offset, db_path=tmp_path / "audit.sqlite")


def test_record_requires_result_id(tmp_path):
    with pytest.raises(ValueError, match="result_id"):
        audit_store.record_run({}, tmp_path / "audit.sqlite")


def test_no_sensitive_fields_are_stored(tmp_path):
    db = tmp_path / "audit.sqlite"
    audit_store.record_run(
        _meta(
            "privacy-run",
            ocr_text="SECRET OCR TEXT",
            fields={"name": "SECRET NAME"},
            filename="secret-passport.png",
            path="/home/user/secret.png",
            api_key="SECRET-KEY",
            selfie_bytes="SECRET-IMAGE",
        ),
        db,
    )
    result = audit_store.list_runs(db_path=db)
    dumped = json.dumps(result)
    for secret in ("SECRET OCR TEXT", "SECRET NAME", "secret-passport.png", "SECRET-KEY", "SECRET-IMAGE"):
        assert secret not in dumped
    with sqlite3.connect(db) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(screening_runs)")}
    assert columns == {"id", *audit_store.META_COLUMNS}


def test_purge_runs_uses_cutoff(tmp_path):
    db = tmp_path / "audit.sqlite"
    audit_store.record_run(_meta("old", created_at="2026-12-20T00:00:00+00:00"), db)
    audit_store.record_run(_meta("new", created_at="2026-12-21T12:00:00+00:00"), db)
    deleted = audit_store.purge_runs(datetime(2026, 12, 21, 0, 0, tzinfo=timezone.utc), db)
    assert deleted == 1
    remaining = audit_store.list_runs(db_path=db)
    assert [item["result_id"] for item in remaining["items"]] == ["new"]


def test_init_db_failure_is_reported(tmp_path):
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("file blocks directory creation")
    with pytest.raises((sqlite3.Error, OSError)):
        audit_store.init_db(blocker / "audit.sqlite")


def _stub_analysis(monkeypatch, tmp_path):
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
    monkeypatch.setattr(
        main,
        "extract_fields",
        lambda path: {"status": "ok", "fields": {"name": {"value": "SECRET OCR NAME", "confidence": 1.0}}},
    )
    monkeypatch.setattr(main, "validate", lambda ocr: {"status": "PASS", "checks": []})
    monkeypatch.setattr(main, "analyze_tampering", lambda image: ({"prediction": "REAL"}, image))
    monkeypatch.setattr(
        main,
        "assess_risk",
        lambda **kw: {
            "risk_level": "LOW",
            "risk_score": 12,
            "reasons": [],
            "signals": {"tampering": "REAL", "identity": "NOT_CHECKED", "deepfake": "CLEAR"},
            "evidence_breakdown": {"validation": {"status": "PASS"}},
            "requires_manual_review": False,
        },
    )
    deepfake = types.ModuleType("backend.services.deepfake_service")
    deepfake.analyze_deepfake = lambda image: {
        "status": "SUCCESS",
        "prediction": "CLEAR",
        "error_code": "DEEPFAKE_MODEL_UNAVAILABLE",
    }
    monkeypatch.setitem(sys.modules, "backend.services.deepfake_service", deepfake)


def test_analysis_records_audit_row_and_endpoint_lists_it(client, tmp_path, monkeypatch):
    db = tmp_path / "custom" / "audit.sqlite"
    monkeypatch.setattr(config, "AUDIT_DB_PATH", db)
    _stub_analysis(monkeypatch, tmp_path)

    response = client.post(
        "/api/analyze",
        files={"document": ("doc.png", b"fake-png-bytes", "image/png")},
    )
    assert response.status_code == 200
    result_id = response.json()["id"]

    listed = client.get("/api/audit/runs")
    assert listed.status_code == 200
    body = listed.json()
    assert body["total"] == 1
    assert body["items"][0]["result_id"] == result_id
    assert body["items"][0]["mode"] == "DEMO"
    assert body["items"][0]["risk_level"] == "LOW"
    assert body["items"][0]["risk_score"] == 12
    assert body["items"][0]["tampering_status"] == "REAL"
    assert body["items"][0]["deepfake_status"] == "CLEAR"
    assert body["items"][0]["validation_status"] == "PASS"
    assert body["items"][0]["error_code"] == "DEEPFAKE_MODEL_UNAVAILABLE"
    assert body["items"][0]["requires_manual_review"] is False
    assert "SECRET OCR NAME" not in listed.text
    assert "doc.png" not in listed.text

    assert client.get("/api/audit/runs?limit=0").status_code == 422
    assert client.get("/api/audit/runs?limit=201").status_code == 422
    assert client.get("/api/audit/runs?offset=-1").status_code == 422


def test_analysis_succeeds_when_audit_database_is_unavailable(client, tmp_path, monkeypatch, caplog):
    blocker = tmp_path / "blocked"
    blocker.write_text("not a directory")
    monkeypatch.setattr(config, "AUDIT_DB_PATH", blocker / "audit.sqlite")
    _stub_analysis(monkeypatch, tmp_path)

    with caplog.at_level(logging.ERROR):
        response = client.post(
            "/api/analyze",
            files={"document": ("doc.png", b"fake-png-bytes", "image/png")},
        )
    assert response.status_code == 200
    assert response.json()["id"]
    assert "Audit metadata could not be recorded" in caplog.text
    assert "SECRET OCR NAME" not in caplog.text


def test_audit_runs_endpoint_requires_api_key_when_configured(client, tmp_path, monkeypatch):
    db = tmp_path / "audit.sqlite"
    audit_store.record_run(_meta("auth-run"), db)
    monkeypatch.setattr(config, "AUDIT_DB_PATH", db)
    monkeypatch.setattr(config, "API_KEY", "test-secret-audit-key")

    assert client.get("/api/audit/runs").status_code == 401
    assert client.get("/api/audit/runs", headers={"X-API-Key": "wrong"}).status_code == 401
    ok = client.get("/api/audit/runs", headers={"X-API-Key": "test-secret-audit-key"})
    assert ok.status_code == 200
    assert ok.json()["total"] == 1
    assert "test-secret-audit-key" not in ok.text


def test_list_runs_filters_by_risk_review_dates_and_id(tmp_path):
    db = tmp_path / "audit.sqlite"
    audit_store.record_run(
        _meta("run-clean", created_at="2026-12-19T08:00:00+00:00", risk_level="LOW",
              requires_manual_review=False),
        db,
    )
    audit_store.record_run(
        _meta("run-review", created_at="2026-12-20T09:00:00+00:00", risk_level="HIGH",
              requires_manual_review=True),
        db,
    )
    audit_store.record_run(
        _meta("run-medium", created_at="2026-12-21T10:00:00+00:00", risk_level="MEDIUM",
              requires_manual_review=True),
        db,
    )

    assert [item["result_id"] for item in audit_store.list_runs(
        risk_level="high", db_path=db)["items"]] == ["run-review"]
    assert [item["result_id"] for item in audit_store.list_runs(
        requires_manual_review=True, db_path=db)["items"]] == ["run-medium", "run-review"]
    assert [item["result_id"] for item in audit_store.list_runs(
        risk_level="LOW", requires_manual_review=False, db_path=db)["items"]] == ["run-clean"]
    assert [item["result_id"] for item in audit_store.list_runs(
        date_from="2026-12-20", date_to="2026-12-20", db_path=db)["items"]] == ["run-review"]
    assert [item["result_id"] for item in audit_store.list_runs(
        query="MEDIUM", db_path=db)["items"]] == ["run-medium"]
    # Search matches the result id only, not sensitive fields.
    assert audit_store.list_runs(query="SECRET", db_path=db)["total"] == 0


def test_list_runs_rejects_invalid_filters(tmp_path):
    db = tmp_path / "audit.sqlite"
    audit_store.init_db(db)
    with pytest.raises(ValueError):
        audit_store.list_runs(risk_level="critical", db_path=db)
    with pytest.raises(ValueError):
        audit_store.list_runs(date_from="not-a-date", db_path=db)
    with pytest.raises(ValueError):
        audit_store.list_runs(date_from="2026-12-22", date_to="2026-12-20", db_path=db)
    with pytest.raises(ValueError):
        audit_store.list_runs(requires_manual_review="yes", db_path=db)


def test_audit_runs_endpoint_applies_filters(tmp_path, monkeypatch):
    db = tmp_path / "audit.sqlite"
    audit_store.record_run(_meta("chain-low", risk_level="LOW",
                                  requires_manual_review=False), db)
    audit_store.record_run(_meta("chain-high", risk_level="HIGH",
                                  requires_manual_review=True), db)
    monkeypatch.setattr(config, "AUDIT_DB_PATH", db)
    monkeypatch.setattr(config, "API_KEY", None)
    with TestClient(app) as client:
        response = client.get(
            "/api/audit/runs",
            params={"q": "chain-high", "risk_level": "HIGH", "manual_review": "true"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["total"] == 1
        assert body["items"][0]["result_id"] == "chain-high"
        assert client.get("/api/audit/runs?risk_level=critical").status_code == 422
        assert client.get("/api/audit/runs?date_from=bad").status_code == 422
