# AI-Based Fake Identity & Document Screening System

An explainable local MVP for screening **synthetic/demo** identity documents. It combines OCR, basic consistency checks, an Error Level Analysis-inspired compression signal, face detection, a configurable risk engine, and an officer-style dashboard.

> **Prototype disclaimer:** This is not an official government verification system, has no access to UIDAI or any government database, and does not determine legal authenticity. Every output is a screening cue for trained human review. Never upload real identity documents to this demo.

## What works today

- Secure local PNG/JPEG/WebP upload with size/type validation and randomized filenames
- Original and enhanced analysis copies kept separately
- Contrast enhancement, denoising, normalization, and aspect-ratio preservation
- Tesseract OCR adapter when installed; graceful warning when it is unavailable
- Structured OCR fields, basic demo-format/date/required-field checks
- MRZ detection and parsing for TD1, TD2 and TD3 layouts, with ICAO 7-3-1 check digits for document number, date of birth, expiry and the composite check, cross-checked against the visual OCR fields
- Compression-inconsistency overlay for visual review
- Face detection and a clearly labelled fallback face/deepfake result
- Explainable score, reasons, stored JSON results, Swagger API documentation, and optional selfie path
- Synthetic specimen generator—no real PII or government documents

The included application starts in **DEMO** mode (`DEMO_MODE=true`, the default in `.env.example`). Set `DEMO_MODE=false` only when trained models are actually wired in — `/api/health` and every analysis result then report **AI MODEL** mode, and health also lists which optional engines (OCR, face model) are installed. An unrecognised `DEMO_MODE` value fails startup instead of silently mislabelling results. The tampering and face results are deterministic heuristics, not model outputs; the interface explicitly says so. A trained, evaluated local checkpoint must be integrated before claiming **AI MODEL** mode.

## Architecture

```text
Browser → FastAPI upload → non-destructive preprocessing
                         ├→ OCR adapter → validation rules
                         ├→ compression/ELA-style signal → overlay
                         └→ face detector → optional future deepfake model
                         → explainable risk engine → dashboard + JSON result
```

The modules in `backend/services/` are intentionally independent, so PaddleOCR, a ResNet tampering model, a pretrained ViT deepfake classifier, or ArcFace face verification can replace their corresponding adapters without changing the API.

## Run locally

Install Python 3.11 or newer, then from this folder:

### Minimal install (core dependencies only)
```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python scripts/generate_demo_dataset.py
uvicorn backend.main:app --reload
```
This installs the FastAPI backend, OCR validation, tampering heuristics, and risk engine. The API starts in DEMO mode. OCR gracefully falls back if EasyOCR is absent.

### Optional AI install
For face verification, deepfake classification, and EasyOCR, install the optional AI stack:

```powershell
pip install -r requirements-ai.txt
```
This adds InsightFace (face detection/embeddings), ONNX Runtime, PyTorch, Transformers, and EasyOCR. Some endpoints that require these models (e.g. `/api/analyze` with a selfie, `/api/face-match`, `/api/deepfake`) will then produce AI‑model results instead of DEMO heuristics.

Open [http://127.0.0.1:8000](http://127.0.0.1:8000), upload `datasets/demo/demo_real_01.png`, and select **Analyze document**. API documentation is available at [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs).

If Windows does not have a `py` launcher, use the Python executable installed from python.org. For OCR, install EasyOCR (`pip install easyocr`, or via the optional AI install above); the adapter in `backend/services/ocr_service.py` uses it. Without EasyOCR the API still runs and returns an explicit OCR `unavailable` status instead of a made-up result. See [CONTRIBUTING.md](CONTRIBUTING.md) for the full setup and test commands.

## Docker

```powershell
docker compose up --build
```

Then open `http://localhost:8000`.

## API

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/health` | Service state and operating mode |
| POST | `/api/analyze` | Full document analysis; `document` plus optional `selfie` form files |
| POST | `/api/ocr` | OCR adapter only |
| POST | `/api/tampering` | Compression-signal analysis only |
| POST | `/api/deepfake` | Face/deepfake adapter only |
| POST | `/api/face-match` | Reserved independent face-match API |
| GET | `/api/result/{id}` | Stored result JSON |
| GET | `/api/audit/runs` | Paginated, non-sensitive screening metadata from the local SQLite audit index |
| POST | `/api/train/evaluate` | Honest baseline status; does not invent metrics |

### Error codes

Failure responses never contain raw exception text, file paths, or stack
traces. They carry a stable `error_code` plus a fixed message (in `note`,
`warning`, or `message`); the full exception is written to the server log.

| `error_code` | Meaning |
|---|---|
| `OCR_ENGINE_UNAVAILABLE` | OCR engine could not process the image |
| `FACE_DETECTOR_UNAVAILABLE` | Face detection failed or is not installed |
| `DEEPFAKE_MODEL_UNAVAILABLE` | Deepfake checkpoint could not be loaded or executed |
| `IDENTITY_MODEL_UNAVAILABLE` | Identity verification model could not be loaded |
| `FORENSICS_MODEL_UNAVAILABLE` | Forensics deepfake checkpoint could not be loaded |
| `INTERNAL_ERROR` | Unexpected server error (generic 500) |

### Audit index

Each successful `POST /api/analyze` run writes one row to a local SQLite database at `AUDIT_DB_PATH` (default `results/audit.sqlite`). The schema stores only non-sensitive metadata: result ID, UTC creation timestamp, runtime mode, risk level and score, manual-review flag, signal statuses (tampering, identity, deepfake, validation) and an optional error code or request ID. It stores no raw OCR text, field values, image bytes, uploaded file names, file paths, selfie data or API keys.

`GET /api/audit/runs?limit=50&offset=0` returns metadata newest first. `limit` must be between 1 and 200, and `offset` must be 0 or greater; invalid values return HTTP 422. The endpoint never returns files or OCR content. Schema initialization is automatic and idempotent, using Python's standard `sqlite3` module. If the database cannot be opened or written, the error is logged server-side and `/api/analyze` still returns its normal result. This route is a local prototype route; when API-key protection or a production auth layer is enabled, protect it with the same policy as the other `/api/*` routes.

`backend.services.audit_store.purge_runs(before)` deletes metadata rows older than a cutoff and returns the deleted count. It is a documented hook for the scheduled file-retention work in issue #14; this feature does not run a scheduler itself.

## Data, models, and evaluation

`scripts/generate_demo_dataset.py` creates fictional, visibly marked **SPECIMEN / DEMO** images. It contains basic real, text-altered, and photo-altered examples and is for interface demonstration—not ML training.

For an actual training experiment:

1. Use legally appropriate public research data and synthetic documents only.
2. Record `original_image`, `source_id`, `manipulation_type`, `manipulated_region`, and label in metadata.
3. Split by `source_id` before creating/loading variants. This prevents leakage of a document and its altered copies across train and test sets.
4. Train a transfer-learned ResNet for tampering and a pretrained ViT plus small classification head for manipulated-face classification; never train a transformer from scratch for this MVP.
5. Train on photo replacement, text alteration, and copy-move; reserve AI-generated-face and recompression/editing for an **unseen** test set.
6. Use `scripts/evaluate.py` to report measured accuracy, precision, recall, F1, and confusion matrices separately for seen and unseen categories. Do not publish numbers until an actual checkpoint is evaluated.

`scripts/train_tampering.py` and `scripts/train_deepfake.py` encode these guardrails and deliberately refuse to fake an experiment when no labelled data is present.

## Security and privacy

Uploads are image-decoded after MIME checking, size limited (default 10 MB), assigned UUID names, never executed, and served only through controlled routes. Do not log OCR content. `scripts/cleanup_uploads.py` removes artifacts older than 24 hours; schedule it locally or with your deployment scheduler. Use environment variables from `.env.example` for deployment configuration.

## Limitations and next steps

MRZ check digits only prove the OCR text is internally consistent. OCR errors, especially confused characters such as 0/O and 1/I, cause false check failures, so a failed MRZ check is a screening warning for manual review, never an authenticity verdict. Documents without a readable MRZ report `detected: false` and keep the existing behaviour.

The demo’s ELA-style overlay can be affected by ordinary recompression and must not be interpreted as proof. Deepfake classification and face matching are unavailable until independently evaluated local models are wired in. Future work: PaddleOCR bounding boxes, trained heatmap-capable models, model cards, calibrated thresholds, auditable SQLite records, role-based access, encrypted storage, and formal bias/robustness evaluation.

## Contributing

Prahari welcomes contributions for **Winter of Code Social (WOCS) 2026** and from any other contributor. This project is taking part in WOCS; it does not claim official WOCS approval or acceptance.

Start here:

- [CONTRIBUTING.md](CONTRIBUTING.md) — setup, repository structure, branch and commit rules, test commands, how to pick an issue, and how to submit a pull request.
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) — the community rules and how to report a problem.
- [Issue tracker](https://github.com/ShubhiySharma/ai-fake-identity-document-screening/issues) — open tasks. Filter by `wocs` for WOCS issues, and by `level 1`, `level 2` or `level 3` for difficulty. `good first issue` marks entry points.
- [Pull request guidelines](CONTRIBUTING.md#9-submit-a-pull-request) — one issue per pull request, the required evidence, and the review expectations.

Quick rules for every contribution:

1. Star this repository and mention that you have done so in your issue proposal.
2. Before coding, comment on the issue with your implementation plan, expected files, tests, and risks.
3. Wait for explicit maintainer approval **and** assignment. Do not code, push commits, or open a PR before both.
4. PRs submitted without prior approval and assignment may be closed without review or merged.
5. Use synthetic data only. Never commit a real identity document, a selfie, personal data, a credential or a model weight.
6. Report the exact test command and its real result. Do not claim a test you did not run.
7. Keep the zero-execution boundary: uploaded files are decoded and analysed, never executed.

New to the project? Read the Level 1 section of [CONTRIBUTING.md](CONTRIBUTING.md#11-guidance-by-difficulty) and pick a `good first issue`.

## License

This project is licensed under the [MIT License](LICENSE). Copyright (c) 2026 Shubhi Sharma.

The MIT License covers the source code in this repository. It does not replace the terms of third-party components:

- **Python packages** (`FastAPI`, `OpenCV`, `NumPy`, `Pillow`, `PyTorch`, `transformers`, and others listed in `requirements.txt`) keep their own licenses. See each package for the exact terms.
- **Pretrained models** are downloaded at runtime and are not distributed here. InsightFace `buffalo_l` and the Hugging Face deepfake checkpoint each carry their own license and usage limits. Check the model card before any use beyond local research. The InsightFace pretrained models are commonly restricted to non-commercial research use.
- **Demo images** in `datasets/demo/` are synthetic specimens created by `scripts/generate_demo_dataset.py`. They contain no real person or real identity document.

Do not assume that the MIT License grants rights that a third-party package or model does not grant.
