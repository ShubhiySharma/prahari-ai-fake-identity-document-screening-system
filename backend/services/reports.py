"""Investigator-facing screening reports built from stored result JSON.

The JSON report keeps the same evidence semantics as the API response and
adds report metadata, check summaries, limitations and available image routes.
The PDF writer uses only the Python standard library and Pillow so report
generation does not need a PDF dependency. Local filesystem paths never appear
in either report format.
"""

from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Mapping

from PIL import Image

REPORT_SCHEMA_VERSION = 1
PAGE_WIDTH = 612
PAGE_HEIGHT = 792
MARGIN = 48
CONTENT_WIDTH = PAGE_WIDTH - MARGIN * 2
BOTTOM_MARGIN = 34

IMAGE_LABELS = (
    ("original", "Original document"),
    ("processed", "Enhanced document"),
    ("heatmap", "ELA / tampering heatmap"),
)

LIMITATIONS = (
    "Prahari is a research screening prototype. Results are cues for trained human review, not official government verification and not definitive proof of fraud or authenticity.",
    "A DEMO heuristic result is not a trained-model prediction. Check each signal block for its reported mode and status.",
    "Missing models, unreadable images or skipped scan-mode checks are reported as unavailable, inconclusive or not checked. They are not successful verifications.",
    "OCR can misread characters. MRZ and field consistency checks inherit OCR errors. Compression signals can be caused by ordinary resaving, screenshots or scan noise.",
    "Automated results and this report do not replace manual identity, document or biometric inspection.",
)


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _safe_image_route(value: Any) -> str | None:
    """Only return controlled relative image routes."""
    if not isinstance(value, str):
        return None
    route = value.strip()
    if route.startswith("/api/files/") or route.startswith("/api/upload/"):
        return route
    return None


def resolve_image_files(
    images: Mapping[str, Any] | None,
    *,
    results_dir: Path,
    uploads_dir: Path,
) -> dict[str, Path]:
    """Map controlled image routes to existing server files."""
    resolved: dict[str, Path] = {}
    for kind, _label in IMAGE_LABELS:
        route = _safe_image_route(_dict(images).get(kind))
        if route is None:
            continue
        name = Path(route).name
        base = results_dir if route.startswith("/api/files/") else uploads_dir
        candidate = base / name
        if candidate.is_file():
            resolved[kind] = candidate
    return resolved


def _safe_barcode(barcode: Any) -> dict[str, Any]:
    payload = _dict(barcode)
    # Raw decoded payloads are not written to stored results and should not be
    # copied into portable reports.
    payload.pop("raw_value", None)
    return payload


def _mrz_summary(ocr: Mapping[str, Any]) -> dict[str, Any]:
    mrz = _dict(ocr.get("mrz"))
    return {
        "detected": bool(mrz.get("detected")),
        "format": mrz.get("format"),
        "status": mrz.get("status"),
        "fields": _dict(mrz.get("fields")),
        "checks": list(mrz.get("checks") or []),
        "note": mrz.get("note"),
    }


def _ocr_summary(ocr: Mapping[str, Any]) -> dict[str, Any]:
    fields = _dict(ocr.get("fields"))
    return {
        "status": ocr.get("status"),
        "warning": ocr.get("warning"),
        "fields": fields,
        "field_count": len(fields),
        "box_count": len(ocr.get("boxes") or []),
        "mrz": _mrz_summary(ocr),
    }


def _forensic_images(
    images: Mapping[str, Any] | None,
    available: Mapping[str, bool] | None,
) -> list[dict[str, Any]]:
    payload = _dict(images)
    items: list[dict[str, Any]] = []
    for kind, label in IMAGE_LABELS:
        route = _safe_image_route(payload.get(kind))
        is_available = bool(route) and (
            True if available is None else bool(available.get(kind))
        )
        items.append(
            {
                "kind": kind,
                "label": label,
                "route": route,
                "available": is_available,
            }
        )
    return items


def build_report(
    result: Mapping[str, Any],
    *,
    created_at: str | None = None,
    available_images: Mapping[str, bool] | None = None,
) -> dict[str, Any]:
    """Build a portable JSON report from one stored analysis result."""
    ocr = _dict(result.get("ocr"))
    validation = _dict(result.get("validation"))
    tampering = _dict(result.get("tampering"))
    deepfake = _dict(result.get("deepfake"))
    face_match = result.get("face_match")
    breakdown = _dict(result.get("evidence_breakdown"))
    reasons = list(result.get("reasons") or [])

    evidence_summary: list[str] = []
    for key, label in (
        ("identity", "Identity"),
        ("tampering", "Tampering"),
        ("deepfake", "Face authenticity"),
        ("validation", "Document validation"),
    ):
        explanation = _dict(breakdown.get(key)).get("explanation")
        if explanation:
            evidence_summary.append(f"{label}: {explanation}")
    if not evidence_summary:
        evidence_summary = reasons

    timestamp = result.get("created_at") or created_at
    if not timestamp:
        timestamp = datetime.now(timezone.utc).isoformat()

    return {
        "report_type": "Prahari screening report",
        "schema_version": REPORT_SCHEMA_VERSION,
        "screening_id": str(result.get("id") or ""),
        "created_at": timestamp,
        "runtime_mode": result.get("mode"),
        "scan_mode": result.get("scan_mode") or "full",
        "risk_assessment": {
            "verdict": result.get("verdict"),
            "verdict_explanation": result.get("verdict_explanation"),
            "level": result.get("screening_risk"),
            "score": result.get("risk_score"),
            "score_type": "engineering_screening_score",
            "score_note": (
                "The score is a transparent screening total for prioritising "
                "human review, not a probability of fraud."
            ),
            "requires_manual_review": bool(result.get("requires_manual_review")),
            "summary_explanation": result.get("summary_explanation"),
            "recommended_action": result.get("recommended_action"),
            "reasons": reasons,
            "contribution_breakdown": {
                key: _dict(breakdown.get(key)).get("contribution_points")
                for key in ("identity", "tampering", "deepfake", "validation")
            },
        },
        "checks": {
            "ocr": _ocr_summary(ocr),
            "barcode": _safe_barcode(result.get("barcode")),
            "validation": validation,
            "tampering": tampering,
            "deepfake": deepfake,
            "face_match": face_match if isinstance(face_match, Mapping) else None,
        },
        "evidence_summary": evidence_summary,
        "forensic_images": _forensic_images(result.get("images"), available_images),
        "limitations": list(LIMITATIONS),
        "disclaimer": result.get("disclaimer") or LIMITATIONS[0],
    }


# ---------------------------------------------------------------------------
# Minimal PDF writer (A4/Letter pages, Helvetica fonts, JPEG image XObjects)
# ---------------------------------------------------------------------------


def _pdf_text(value: Any) -> str:
    text = str(value if value is not None else "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text.encode("latin-1", "replace").decode("latin-1")


def _pdf_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrap_text(text: str, max_chars: int) -> list[str]:
    lines: list[str] = []
    for paragraph in text.split("\n"):
        if not paragraph:
            lines.append("")
            continue
        words = paragraph.split()
        current = ""
        for word in words:
            while len(word) > max_chars:
                if current:
                    lines.append(current)
                    current = ""
                lines.append(word[:max_chars])
                word = word[max_chars:]
            candidate = f"{current} {word}".strip() if current else word
            if len(candidate) <= max_chars:
                current = candidate
            else:
                lines.append(current)
                current = word
        if current:
            lines.append(current)
    return lines or [""]


class _PdfLayout:
    def __init__(self) -> None:
        self.pages: list[list[str]] = []
        self.images: list[dict[str, Any]] = []
        self._y = 0
        self.new_page()

    def new_page(self) -> None:
        self.pages.append([])
        self._y = PAGE_HEIGHT - MARGIN

    def _current(self) -> list[str]:
        return self.pages[-1]

    def ensure_space(self, height: float) -> None:
        if self._y - height < BOTTOM_MARGIN:
            self.new_page()

    def text(
        self,
        value: Any,
        *,
        size: float = 10,
        bold: bool = False,
        indent: float = 0,
        spacing_before: float = 0,
        spacing_after: float = 2,
        max_chars: int | None = None,
    ) -> None:
        text = _pdf_text(value)
        line_height = size * 1.38
        if max_chars is None:
            usable_width = CONTENT_WIDTH - indent
            max_chars = max(16, int(usable_width / (size * 0.53)))
        lines = _wrap_text(text, max_chars)
        self.ensure_space(spacing_before + len(lines) * line_height + spacing_after)
        self._y -= spacing_before
        font = "F2" if bold else "F1"
        for line in lines:
            if self._y - line_height < BOTTOM_MARGIN:
                self.new_page()
            self._y -= line_height
            if line:
                escaped = _pdf_escape(line)
                self._current().append(
                    f"BT /{font} {size:g} Tf 1 0 0 1 {MARGIN + indent:g} "
                    f"{self._y:g} Tm ({escaped}) Tj ET\n"
                )
        self._y -= spacing_after

    def heading(self, title: str) -> None:
        self.text(title, size=13, bold=True, spacing_before=12, spacing_after=4)
        self._current().append(
            f"0.75 0.80 0.84 RG 0.7 w {MARGIN} {self._y + 2:g} m "
            f"{PAGE_WIDTH - MARGIN} {self._y + 2:g} l S\n"
        )
        self._y -= 4

    def bullet(self, value: Any) -> None:
        self.text(f"- {value}", indent=6)

    def key_value(self, label: str, value: Any) -> None:
        text = _pdf_text(value)
        if text:
            self.text(f"{label}: {text}", indent=2)

    def add_image(self, label: str, path: Path) -> None:
        try:
            with Image.open(path) as source:
                image = source.convert("RGB")
                buffer = BytesIO()
                image.save(buffer, format="JPEG", quality=82, optimize=True)
                width, height = image.size
        except Exception:
            self.text(f"{label}: image could not be embedded.", indent=2)
            return
        if width <= 0 or height <= 0 or not buffer.getvalue():
            self.text(f"{label}: image could not be embedded.", indent=2)
            return

        max_width = CONTENT_WIDTH - 12
        max_height = 220
        scale = min(max_width / width, max_height / height)
        draw_width = max(1.0, width * scale)
        draw_height = max(1.0, height * scale)
        block_height = draw_height + 30
        self.ensure_space(block_height)
        self.text(label, size=10, bold=True, indent=2, spacing_after=2)
        image_index = len(self.images)
        self.images.append(
            {
                "name": f"Im{image_index}",
                "width": width,
                "height": height,
                "bytes": buffer.getvalue(),
            }
        )
        x = MARGIN + max(0.0, (CONTENT_WIDTH - draw_width) / 2)
        y = self._y - draw_height
        self._current().append(
            f"q {draw_width:.2f} 0 0 {draw_height:.2f} {x:.2f} {y:.2f} cm "
            f"/Im{image_index} Do Q\n"
        )
        self._y = y - 10

    def build(self) -> bytes:
        page_count = len(self.pages)
        first_image_id = 5
        first_page_id = first_image_id + len(self.images)
        page_ids: list[int] = []
        objects: dict[int, bytes] = {}
        for index in range(page_count):
            content_id = first_page_id + index * 2
            page_id = content_id + 1
            page_ids.append(page_id)
            content = "".join(self.pages[index]).encode("latin-1", "replace")
            objects[content_id] = (
                f"<< /Length {len(content)} >>\nstream\n".encode("ascii")
                + content
                + b"endstream"
            )
            xobjects = " ".join(
                f"/{image['name']} {first_image_id + idx} 0 R"
                for idx, image in enumerate(self.images)
            )
            xobject_entry = f" /XObject << {xobjects} >>" if xobjects else ""
            objects[page_id] = (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_WIDTH} {PAGE_HEIGHT}] "
                f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >>{xobject_entry} >> "
                f"/Contents {content_id} 0 R >>"
            ).encode("ascii")

        kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
        objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
        objects[2] = f"<< /Type /Pages /Kids [{kids}] /Count {page_count} >>".encode("ascii")
        objects[3] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
        objects[4] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>"
        for idx, image in enumerate(self.images):
            payload = image["bytes"]
            header = (
                f"<< /Type /XObject /Subtype /Image /Width {image['width']} "
                f"/Height {image['height']} /ColorSpace /DeviceRGB "
                f"/BitsPerComponent 8 /Filter /DCTDecode /Length {len(payload)} >>\nstream\n"
            ).encode("ascii")
            objects[first_image_id + idx] = header + payload + b"\nendstream"

        total_objects = max(objects) + 1
        output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = [0] * total_objects
        for object_id in range(1, total_objects):
            offsets[object_id] = len(output)
            output.extend(f"{object_id} 0 obj\n".encode("ascii"))
            output.extend(objects[object_id])
            output.extend(b"\nendobj\n")

        xref_offset = len(output)
        output.extend(f"xref\n0 {total_objects}\n".encode("ascii"))
        output.extend(b"0000000000 65535 f \n")
        for object_id in range(1, total_objects):
            output.extend(f"{offsets[object_id]:010d} 00000 n \n".encode("ascii"))
        output.extend(
            (
                f"trailer\n<< /Size {total_objects} /Root 1 0 R >>\n"
                f"startxref\n{xref_offset}\n%%EOF\n"
            ).encode("ascii")
        )
        return bytes(output)


def render_pdf(
    report: Mapping[str, Any],
    image_files: Mapping[str, Path] | None = None,
) -> bytes:
    """Render a structured report as a multi-page PDF."""
    layout = _PdfLayout()
    layout.text("PRAHARI", size=10, bold=True, spacing_after=1)
    layout.text("Identity Document Screening Report", size=20, bold=True, spacing_after=6)
    layout.text(
        "Research screening cues for human review. Not official government verification "
        "and not definitive proof of fraud or authenticity.",
        size=9,
        spacing_after=8,
    )

    layout.key_value("Screening ID", report.get("screening_id"))
    layout.key_value("Timestamp (UTC)", report.get("created_at"))
    layout.key_value("Runtime mode", report.get("runtime_mode"))
    layout.key_value("Scan mode", report.get("scan_mode"))
    layout.key_value("Report schema", report.get("schema_version"))

    risk = _dict(report.get("risk_assessment"))
    layout.heading("Risk assessment")
    layout.key_value("Risk level", risk.get("level"))
    layout.key_value("Screening score", f"{risk.get('score')}/100")
    layout.key_value("Score type", risk.get("score_note"))
    layout.key_value(
        "Manual review required",
        "Yes" if risk.get("requires_manual_review") else "No",
    )
    layout.key_value("Recommended action", risk.get("recommended_action"))
    layout.key_value("Summary", risk.get("summary_explanation"))
    breakdown = _dict(risk.get("contribution_breakdown"))
    if breakdown:
        layout.text(
            "Risk contribution points: "
            + ", ".join(f"{key}={value}" for key, value in breakdown.items()),
            indent=2,
        )

    layout.heading("Evidence summary")
    for item in report.get("evidence_summary") or []:
        layout.bullet(item)
    for reason in risk.get("reasons") or []:
        if reason not in (report.get("evidence_summary") or []):
            layout.bullet(reason)

    checks = _dict(report.get("checks"))
    layout.heading("Individual check results")

    ocr = _dict(checks.get("ocr"))
    layout.text(
        f"OCR: {ocr.get('status') or 'unavailable'} ({ocr.get('field_count', 0)} structured fields)",
        bold=True,
        spacing_before=4,
    )
    for key, field in _dict(ocr.get("fields")).items():
        value = field.get("value") if isinstance(field, Mapping) else field
        confidence = field.get("confidence") if isinstance(field, Mapping) else None
        confidence_text = (
            f" (confidence {confidence})" if confidence is not None else ""
        )
        layout.key_value(str(key).replace("_", " ").title(), f"{value}{confidence_text}")

    mrz = _dict(ocr.get("mrz"))
    layout.text(
        f"MRZ: {mrz.get('status') or 'not detected'}"
        + (f" ({mrz.get('format')})" if mrz.get("format") else ""),
        bold=True,
        spacing_before=4,
    )
    for check in mrz.get("checks") or []:
        if isinstance(check, Mapping):
            layout.key_value(
                str(check.get("name") or "check"),
                f"{check.get('status')} - {check.get('note') or ''}".strip(" -"),
            )

    barcode = _dict(checks.get("barcode"))
    layout.text(
        f"Barcode: {barcode.get('status') or 'unknown'}"
        + (f" ({barcode.get('symbology')})" if barcode.get("symbology") else ""),
        bold=True,
        spacing_before=4,
    )
    if barcode.get("matches_ocr_id") is not None:
        layout.key_value("Matches OCR identifier", barcode.get("matches_ocr_id"))

    validation = _dict(checks.get("validation"))
    layout.text(
        f"Document validation: {validation.get('status') or 'unknown'}",
        bold=True,
        spacing_before=4,
    )
    for check in validation.get("checks") or []:
        if isinstance(check, Mapping):
            note = f" - {check.get('note')}" if check.get("note") else ""
            layout.key_value(str(check.get("rule") or "rule"), f"{check.get('status')}{note}")

    tampering = _dict(checks.get("tampering"))
    layout.text(
        f"Tampering: {tampering.get('prediction') or 'unknown'}"
        + (f" ({tampering.get('mode')})" if tampering.get("mode") else ""),
        bold=True,
        spacing_before=4,
    )
    if tampering.get("tamper_probability") is not None:
        layout.key_value("Compression signal estimate", tampering.get("tamper_probability"))
    if tampering.get("note"):
        layout.key_value("Note", tampering.get("note"))
    regions = tampering.get("suspicious_regions") or []
    layout.key_value("Suspicious regions", len(regions))
    for region in regions:
        if isinstance(region, Mapping):
            layout.key_value(
                f"Region #{region.get('rank', '?')}",
                f"x={region.get('x')} y={region.get('y')} "
                f"width={region.get('width')} height={region.get('height')} "
                f"strength={region.get('strength')}",
            )

    face_match = checks.get("face_match")
    layout.text("Face detection and identity:", bold=True, spacing_before=4)
    if isinstance(face_match, Mapping):
        layout.key_value("Identity decision", face_match.get("decision") or face_match.get("prediction"))
        layout.key_value("Identity status", face_match.get("status"))
        layout.key_value("Impersonation probability", face_match.get("impersonation_probability"))
        layout.key_value("Cosine similarity", face_match.get("cosine_similarity"))
        layout.key_value("Document faces", face_match.get("document_face_count"))
        layout.key_value("Selfie faces", face_match.get("selfie_face_count"))
        layout.key_value("Explanation", face_match.get("explanation") or face_match.get("note"))
    else:
        layout.text("Not requested or not completed in this scan.", indent=2)

    deepfake = _dict(checks.get("deepfake"))
    layout.text(
        f"Face authenticity / deepfake: {deepfake.get('prediction') or deepfake.get('status') or 'unknown'}",
        bold=True,
        spacing_before=4,
    )
    layout.key_value("Status", deepfake.get("status"))
    layout.key_value("Manipulation estimate", deepfake.get("manipulation_probability_estimate"))
    layout.key_value("Face count", deepfake.get("face_count"))
    layout.key_value("Note", deepfake.get("note"))

    layout.heading("Available forensic images")
    image_files = dict(image_files or {})
    for item in report.get("forensic_images") or []:
        if not isinstance(item, Mapping):
            continue
        kind = item.get("kind")
        route = item.get("route") or "not available"
        if item.get("available"):
            layout.key_value(str(item.get("label") or kind), route)
        else:
            layout.key_value(str(item.get("label") or kind), "not available")
        path = image_files.get(str(kind)) if item.get("available") else None
        if path is not None and Path(path).is_file():
            layout.add_image(str(item.get("label") or kind), Path(path))

    layout.heading("Limitations and human-review disclaimer")
    for item in report.get("limitations") or []:
        layout.bullet(item)
    layout.text(report.get("disclaimer") or "", size=9, spacing_before=4)
    return layout.build()
