"""Unit tests ensuring ocr_service.extract_fields never invents fallback confidence."""

from unittest.mock import patch

from backend.services import ocr_service

_BOX = [[0, 0], [100, 0], [100, 20], [0, 20]]


class _FakeReader:
    def __init__(self, detections):
        self._detections = detections

    def readtext(self, _path):
        return self._detections


def test_matched_box_keeps_rounded_confidence():
    detections = [
        (_BOX, "NAME: SYNTHETIC SPECIMEN", 0.9234),
        (_BOX, "DOC ID: SPEC-1234-5678", 0.816),
    ]
    with patch.object(ocr_service, "get_ocr_reader", return_value=_FakeReader(detections)):
        result = ocr_service.extract_fields("synthetic.png")

    assert result["fields"]["name"] == {"value": "SYNTHETIC SPECIMEN", "confidence": 0.92}
    assert result["fields"]["id_number"] == {"value": "SPEC-1234-5678", "confidence": 0.82}


def test_unmatched_field_returns_none_not_fabricated_85():
    # Split across two boxes so `one_line` matches "SYNTHETIC SPECIMEN", not any single box.
    detections = [
        (_BOX, "NAME: SYNTHETIC", 0.90),
        (_BOX, "SPECIMEN", 0.88),
    ]
    with patch.object(ocr_service, "get_ocr_reader", return_value=_FakeReader(detections)):
        result = ocr_service.extract_fields("synthetic.png")

    assert result["fields"]["name"]["value"] == "SYNTHETIC\nSPECIMEN"
    assert result["fields"]["name"]["confidence"] is None


def test_case_insensitive_box_match_preserves_confidence():
    detections = [
        (_BOX, "name: synthetic alice", 0.774),
        (_BOX, "NATIONALITY: IND", 0.951),
    ]
    with patch.object(ocr_service, "get_ocr_reader", return_value=_FakeReader(detections)):
        result = ocr_service.extract_fields("synthetic.png")

    assert result["fields"]["name"] == {"value": "synthetic alice", "confidence": 0.77}
    assert result["fields"]["nationality"] == {"value": "IND", "confidence": 0.95}
