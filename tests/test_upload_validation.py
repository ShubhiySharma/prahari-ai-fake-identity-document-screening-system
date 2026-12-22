"""Upload hardening and streamed size limits (issue #35)."""

from __future__ import annotations

import asyncio
import io
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image
from starlette.datastructures import Headers, UploadFile

from backend import main
from backend.core import config
from backend.core.executor import analysis_lifespan
from backend.main import app


def _save_image_sync(upload: UploadFile) -> Path:
    async def run():
        async with analysis_lifespan(app):
            return await main.save_image(upload)

    return asyncio.run(run())


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client


def _image_bytes(fmt: str, size: tuple[int, int] = (32, 32)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, (200, 180, 160)).save(buffer, format=fmt)
    return buffer.getvalue()


def _upload(data: bytes, content_type: str, filename: str = "sample.bin") -> UploadFile:
    return UploadFile(
        file=io.BytesIO(data),
        filename=filename,
        headers=Headers({"content-type": content_type}),
    )


@pytest.fixture()
def upload_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "UPLOADS", tmp_path)
    monkeypatch.setattr(main, "RESULTS", tmp_path)
    return tmp_path


@pytest.mark.parametrize(
    "fmt,content_type,suffix",
    [
        ("PNG", "image/png", ".png"),
        ("JPEG", "image/jpeg", ".jpg"),
        ("WEBP", "image/webp", ".webp"),
    ],
)
def test_valid_formats_are_accepted(upload_dir, fmt, content_type, suffix):
    path = _save_image_sync(_upload(_image_bytes(fmt), content_type, "valid"))
    assert path.exists()
    assert path.parent == upload_dir
    assert path.suffix == suffix
    assert len(path.stem) == 32


def test_spoofed_content_type_is_rejected_without_leftover(upload_dir):
    with pytest.raises(HTTPException) as error:
        _save_image_sync(_upload(b"this is not a png", "image/png"))
    assert error.value.status_code == 415
    assert list(upload_dir.iterdir()) == []


def test_oversize_upload_streams_and_stops(upload_dir, monkeypatch):
    monkeypatch.setattr(main, "MAX_UPLOAD_BYTES", 1024)
    calls = []

    class GuardedStream(io.BytesIO):
        def read(self, size=-1):
            calls.append(size)
            if size is None or size < 0:
                raise AssertionError("upload must not be read in one unbounded call")
            return super().read(min(size, 256))

    upload = UploadFile(
        file=GuardedStream(b"\x89PNG\r\n\x1a\n" + b"x" * 4096),
        filename="big.png",
        headers=Headers({"content-type": "image/png"}),
    )
    with pytest.raises(HTTPException) as error:
        _save_image_sync(upload)
    assert error.value.status_code == 413
    assert calls and all(size > 0 for size in calls)
    assert list(upload_dir.iterdir()) == []


def test_empty_upload_is_rejected(upload_dir):
    with pytest.raises(HTTPException) as error:
        _save_image_sync(_upload(b"", "image/png"))
    assert error.value.status_code == 413
    assert list(upload_dir.iterdir()) == []


def test_pixel_limit_is_enforced(upload_dir, monkeypatch):
    monkeypatch.setattr(main, "MAX_IMAGE_PIXELS", 100)
    with pytest.raises(HTTPException) as error:
        _save_image_sync(_upload(_image_bytes("PNG", (20, 20)), "image/png"))
    assert error.value.status_code == 422
    assert "limit" in error.value.detail.lower()
    assert list(upload_dir.iterdir()) == []


def test_dimension_limit_is_enforced(upload_dir, monkeypatch):
    monkeypatch.setattr(main, "MAX_IMAGE_DIMENSION", 16)
    with pytest.raises(HTTPException) as error:
        _save_image_sync(_upload(_image_bytes("PNG", (20, 20)), "image/png"))
    assert error.value.status_code == 422
    assert list(upload_dir.iterdir()) == []


def test_truncated_image_returns_422_without_leak(upload_dir):
    data = _image_bytes("PNG", (64, 64))
    truncated = data[: len(data) // 2]
    with pytest.raises(HTTPException) as error:
        _save_image_sync(_upload(truncated, "image/png"))
    assert error.value.status_code == 422
    assert error.value.detail == "The uploaded file is not a readable image."
    assert list(upload_dir.iterdir()) == []


def test_cv2_failure_removes_file(upload_dir, monkeypatch):
    monkeypatch.setattr(main.cv2, "imread", lambda path: None)
    with pytest.raises(HTTPException) as error:
        _save_image_sync(_upload(_image_bytes("PNG"), "image/png"))
    assert error.value.status_code == 422
    assert list(upload_dir.iterdir()) == []


def test_api_rejects_spoofed_and_truncated_uploads(client, upload_dir):
    spoofed = client.post(
        "/api/ocr",
        files={"document": ("bad.png", b"not really a png", "image/png")},
    )
    assert spoofed.status_code == 415
    assert list(upload_dir.iterdir()) == []

    data = _image_bytes("PNG", (64, 64))
    truncated = client.post(
        "/api/ocr",
        files={"document": ("cut.png", data[: len(data) // 2], "image/png")},
    )
    assert truncated.status_code == 422
    assert "Traceback" not in truncated.text
    assert list(upload_dir.iterdir()) == []


def test_api_accepts_valid_upload_without_changing_response_shape(client, upload_dir, monkeypatch):
    monkeypatch.setattr(main, "extract_fields", lambda path: {"status": "ok", "fields": {}})
    response = client.post(
        "/api/ocr",
        files={"document": ("valid.png", _image_bytes("PNG"), "image/png")},
    )
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "fields": {}}
    files = list(upload_dir.iterdir())
    assert len(files) == 1
    assert files[0].suffix == ".png"


def test_parse_positive_int():
    assert config.parse_positive_int("LIMIT", None, 10) == 10
    assert config.parse_positive_int("LIMIT", "", 10) == 10
    assert config.parse_positive_int("LIMIT", " 42 ", 10) == 42
    for bad in ("0", "-1", "abc"):
        with pytest.raises(ValueError, match="LIMIT"):
            config.parse_positive_int("LIMIT", bad, 10)
