import cv2
import numpy as np
import pytest

from backend.services import barcode_service as service


@pytest.mark.parametrize("payload,expected", [("TEST-1234", True), ("TEST-9999", False)])
def test_generated_qr(monkeypatch, payload, expected):
    monkeypatch.setattr(service, "optional_reader", lambda: None)
    qr = cv2.QRCodeEncoder_create().encode(payload)
    qr = cv2.copyMakeBorder(qr, 4, 4, 4, 4, cv2.BORDER_CONSTANT, value=255)
    image = cv2.resize(qr, None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST)
    result = service.screen_barcode(image, {"fields": {"id_number": {"value": "test 1234"}}})
    assert result["detected"]
    assert result["raw_value"] == payload
    assert result["matches_ocr_id"] is expected


def test_blank_without_optional_decoder(monkeypatch):
    monkeypatch.setattr(service, "optional_reader", lambda: None)
    result = service.screen_barcode(np.full((128, 128), 255, np.uint8), {})
    assert not result["detected"]
    assert result["status"] == "not_detected"
    assert result["optional_decoder_status"] == "unavailable"


def test_invalid_image(monkeypatch):
    monkeypatch.setattr(service, "optional_reader", lambda: None)
    assert service.screen_barcode(None, {})["status"] == "unavailable"


def test_corrupt_qr(monkeypatch):
    monkeypatch.setattr(service, "optional_reader", lambda: None)
    image = cv2.QRCodeEncoder_create().encode("TEST-1234")
    image[:, image.shape[1] // 2:] = 255
    result = service.screen_barcode(image, {})
    assert result["matches_ocr_id"] is None
