"""Unit tests ensuring ocr_service preserves measured OCR confidence without fabricating 0.85."""

from backend.services import ocr_service

_BOX = [[0, 0], [100, 0], [100, 20], [0, 20]]


def test_parse_entries_keeps_measured_rounded_confidence():
    raw_results = [
        (_BOX, "NAME: ALICE SHARMA", 0.9234),
        ([[0, 40], [180, 40], [180, 60], [0, 60]], "DOC ID: SPEC-1234-5678", 0.816),
    ]
    entries = ocr_service._entries(raw_results)
    fields, _rows_info, _joined = ocr_service._parse_entries(entries)

    assert fields["name"] == {"value": "ALICE SHARMA", "confidence": 0.92}
    assert fields["id_number"] == {"value": "SPEC-1234-5678", "confidence": 0.82}


def test_parse_entries_averages_row_confidence_not_fabricated_85():
    raw_results = [
        (_BOX, "NAME: ALICE", 0.90),
        ([[110, 0], [210, 0], [210, 20], [110, 20]], "SHARMA", 0.70),
    ]
    entries = ocr_service._entries(raw_results)
    fields, _rows_info, _joined = ocr_service._parse_entries(entries)

    assert fields["name"]["value"] == "ALICE SHARMA"
    assert fields["name"]["confidence"] == 0.80


def test_case_insensitive_extraction_preserves_confidence():
    raw_results = [
        (_BOX, "name: synthetic alice", 0.774),
        ([[0, 40], [180, 40], [180, 60], [0, 60]], "NATIONALITY: IND", 0.951),
    ]
    entries = ocr_service._entries(raw_results)
    fields, _rows_info, _joined = ocr_service._parse_entries(entries)

    assert fields["name"] == {"value": "synthetic alice", "confidence": 0.77}
    assert fields["nationality"] == {"value": "IND", "confidence": 0.95}
