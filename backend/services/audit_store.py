"""SQLite audit index for non-sensitive screening metadata.

Only whitelisted metadata fields are stored. Raw OCR text, field values,
image bytes, file names, paths and credentials are never written here.

The store uses only the standard library ``sqlite3`` module. Operations
raise ``sqlite3.Error`` / ``OSError`` on database failure; callers decide
whether an audit outage should fail the request (it must not fail a
successful screening).
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from backend.core import config

SCHEMA_VERSION = 1
MIN_LIMIT = 1
MAX_LIMIT = 200
DEFAULT_LIMIT = 50

# Columns exposed to callers. ``id`` stays internal for stable ordering.
META_COLUMNS = (
    "result_id",
    "created_at",
    "mode",
    "risk_level",
    "risk_score",
    "requires_manual_review",
    "tampering_status",
    "identity_status",
    "deepfake_status",
    "validation_status",
    "error_code",
    "request_id",
)

PUBLIC_FIELDS = (
    "result_id",
    "created_at",
    "mode",
    "risk_level",
    "risk_score",
    "requires_manual_review",
    "tampering_status",
    "identity_status",
    "deepfake_status",
    "validation_status",
    "error_code",
    "request_id",
)


def _resolve_path(db_path: str | Path | None) -> Path:
    return Path(db_path) if db_path is not None else Path(config.AUDIT_DB_PATH)


def _connect(db_path: str | Path | None) -> sqlite3.Connection:
    path = _resolve_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path), timeout=5.0)
    connection.row_factory = sqlite3.Row
    return connection


def _ensure_schema(connection: sqlite3.Connection) -> None:
    with connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_schema_version (
                version INTEGER PRIMARY KEY
            )
            """
        )
        connection.execute(
            "INSERT OR IGNORE INTO audit_schema_version (version) VALUES (?)",
            (SCHEMA_VERSION,),
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS screening_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                result_id TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL,
                mode TEXT,
                risk_level TEXT,
                risk_score INTEGER,
                requires_manual_review INTEGER,
                tampering_status TEXT,
                identity_status TEXT,
                deepfake_status TEXT,
                validation_status TEXT,
                error_code TEXT,
                request_id TEXT
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_screening_runs_created_at "
            "ON screening_runs (created_at DESC, id DESC)"
        )


def init_db(db_path: str | Path | None = None) -> None:
    """Create the schema and version row. Safe to call repeatedly."""
    with closing(_connect(db_path)) as connection:
        _ensure_schema(connection)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalise_timestamp(value: datetime | str | None) -> str:
    if value is None:
        return _utc_now()
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()
    return str(value)


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _optional_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    return int(value)


def _optional_bool(value: Any) -> int | None:
    if value is None:
        return None
    return int(bool(value))


def record_run(meta: Mapping[str, Any], db_path: str | Path | None = None) -> int:
    """Insert one screening metadata row from whitelisted fields only.

    Unknown keys are ignored so callers cannot accidentally persist
    sensitive data. ``result_id`` is required.
    """
    result_id = _optional_str(meta.get("result_id"))
    if result_id is None:
        raise ValueError("result_id is required")
    row = {
        "result_id": result_id,
        "created_at": _normalise_timestamp(meta.get("created_at")),
        "mode": _optional_str(meta.get("mode")),
        "risk_level": _optional_str(meta.get("risk_level")),
        "risk_score": _optional_int(meta.get("risk_score")),
        "requires_manual_review": _optional_bool(meta.get("requires_manual_review")),
        "tampering_status": _optional_str(meta.get("tampering_status")),
        "identity_status": _optional_str(meta.get("identity_status")),
        "deepfake_status": _optional_str(meta.get("deepfake_status")),
        "validation_status": _optional_str(meta.get("validation_status")),
        "error_code": _optional_str(meta.get("error_code")),
        "request_id": _optional_str(meta.get("request_id")),
    }
    with closing(_connect(db_path)) as connection:
        _ensure_schema(connection)
        with connection:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO screening_runs (
                    result_id, created_at, mode, risk_level, risk_score,
                    requires_manual_review, tampering_status, identity_status,
                    deepfake_status, validation_status, error_code, request_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                tuple(row[column] for column in META_COLUMNS),
            )
            if cursor.lastrowid:
                return int(cursor.lastrowid)
            existing = connection.execute(
                "SELECT id FROM screening_runs WHERE result_id = ?", (result_id,)
            ).fetchone()
            return int(existing["id"])


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    result = {field: row[field] for field in PUBLIC_FIELDS}
    if result["requires_manual_review"] is not None:
        result["requires_manual_review"] = bool(result["requires_manual_review"])
    return result


def list_runs(
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Return newest-first metadata with total count."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not MIN_LIMIT <= limit <= MAX_LIMIT:
        raise ValueError(f"limit must be an integer between {MIN_LIMIT} and {MAX_LIMIT}")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("offset must be a non-negative integer")

    with closing(_connect(db_path)) as connection:
        _ensure_schema(connection)
        total = int(connection.execute("SELECT COUNT(*) FROM screening_runs").fetchone()[0])
        rows = connection.execute(
            f"""
            SELECT {', '.join(PUBLIC_FIELDS)}
            FROM screening_runs
            ORDER BY created_at DESC, id DESC
            LIMIT ? OFFSET ?
            """,
            (limit, offset),
        ).fetchall()
    return {
        "items": [_row_to_dict(row) for row in rows],
        "limit": limit,
        "offset": offset,
        "total": total,
    }


def purge_runs(
    before: datetime | str,
    db_path: str | Path | None = None,
) -> int:
    """Delete rows older than ``before`` and return the deleted count.

    This is the hook for the retention policy tracked in issue #14.
    """
    cutoff = _normalise_timestamp(before)
    with closing(_connect(db_path)) as connection:
        _ensure_schema(connection)
        with connection:
            cursor = connection.execute(
                "DELETE FROM screening_runs WHERE created_at < ?", (cutoff,)
            )
            return int(cursor.rowcount or 0)
