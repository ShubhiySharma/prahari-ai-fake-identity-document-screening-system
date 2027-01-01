# AI-Based Fake Identity & Document Screening System

[![CI](https://github.com/ShubhiySharma/prahari-ai-fake-identity-document-screening-system/actions/workflows/ci.yml/badge.svg)](https://github.com/ShubhiySharma/prahari-ai-fake-identity-document-screening-system/actions/workflows/ci.yml)

An explainable local MVP for screening **synthetic/demo** identity documents. It combines OCR, basic consistency checks, an Error Level Analysis-inspired compression signal, face detection, a configurable risk engine, and an officer-style dashboard.

> **Prototype disclaimer:** This is not an official government verification system, has no access to UIDAI or any government database, and does not determine legal authenticity. Every output is a screening cue for trained human review. Never upload real identity documents to this demo.

## What works today

- Guided six-step screening workbench with browser-side image quality measurements, four configurable scan modes, an evidence explorer, an interactive forensic image viewer, metadata-only history with filters, and downloadable PDF/JSON investigator reports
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

## Checks

GitHub Actions runs Ruff's fatal-error checks, Python and frontend syntax checks, an app import check, and the offline tests on every push and pull request. The regular test job uses `requirements.txt` only and excludes tests needing ignored model/data artifacts or the optional AI stack; Hugging Face model downloads are disabled. The optional deepfake adapter tests can be run manually with **Actions → CI → Run workflow**; that job installs `requirements-ai.txt` and keeps Hugging Face offline.

## Docker

The default image runs as the non-root user `prahari` (UID/GID `10001`), copies only the build context allowed by `.dockerignore`, creates `/app/uploads`, `/app/results`, and `/app/reports` with ownership for that user, and includes no optional AI packages.

```powershell
docker compose up --build
```

Then open `http://localhost:8000`. The image defines a `HEALTHCHECK` that runs every 10 seconds (5-second timeout, 5-second start period, 3 retries) using Python's standard library `urllib.request.urlopen("http://127.0.0.1:8000/api/health", timeout=5)`. It exits non-zero when the health endpoint is unavailable, so no `curl` package is needed. Check container health with:

```powershell
docker compose ps
docker inspect --format "{{json .State.Health}}" <container-name-or-id>
```

To build and run the image directly:

```powershell
docker build -t prahari-test .
docker run --rm -p 8000:8000 prahari-test
```

No secret, `.env` file, model weight, virtual environment, cache, upload, result, report, or large local dataset is copied into the image. Environment variables remain runtime configuration; the default image is still demo/core-only.

### Bind-mount permissions on Linux and macOS

`docker-compose.yml` bind-mounts `./uploads` and `./results` into the container. Because the container runs as UID/GID `10001`, those host directories must be writable by UID `10001` on Linux. Docker creates missing bind-mount directories as root, which can make uploads and result writes fail. Before starting Compose on Linux, prepare them:

```bash
mkdir -p uploads results
sudo chown -R 10001:10001 uploads results
```

On Docker Desktop for Windows and macOS, bind-mount permissions are usually translated automatically. If writes still fail, apply the same ownership preparation inside the Linux VM/context or use named volumes. Do not switch the container back to root to work around host permissions.

## API

See the [API guide](docs/api-guide.md) for copy-pasteable curl examples.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/health` | Service state, operating mode, and upload limit |
| POST | `/api/analyze` | Document analysis; `document`, optional `selfie`, optional `scan_mode` (`quick`, `full`, `identity`, `integrity`; default `full`) |
| POST | `/api/ocr` | OCR adapter only |
| POST | `/api/tampering` | Compression-signal analysis only |
| POST | `/api/deepfake` | Face/deepfake adapter only |
| POST | `/api/face-match` | Reserved independent face-match API |
| GET | `/api/result/{id}` | Stored result JSON |
| GET | `/api/audit/runs` | Paginated, non-sensitive metadata with optional `q`, `risk_level`, `manual_review`, `date_from`, `date_to` filters |
| GET | `/api/report/{id}` | Downloadable investigator report; set `format=json` or `format=pdf` |
| POST | `/api/train/evaluate` | Honest baseline status; does not invent metrics |

### Guided workbench and screening modes

The dashboard at `/` is a six-step workbench: upload, browser-side image quality pre-check, analysis configuration, screening, evidence exploration, and report preparation. It uses only the actual `/api/analyze` response fields. Missing, skipped or failed services remain visible as `UNAVAILABLE`, `INCONCLUSIVE`, `UNKNOWN`, `WARNING` or `FAILED`; they are never converted to a pass.

`POST /api/analyze` accepts an optional `scan_mode` form field:

| Mode | Services requested | Notes |
|---|---|---|
| `quick` | OCR, validation, ELA tampering | Skips barcode, deepfake and identity checks. |
| `full` | OCR, validation, barcode, tampering, deepfake, and identity when a selfie is supplied | Backwards-compatible default. With a selfie, face authenticity runs on the selfie instead of the document portrait. |
| `identity` | OCR, validation, tampering, identity, selfie face authenticity | Requires `selfie`; returns HTTP 422 before saving files when it is missing. Skips barcode. |
| `integrity` | OCR, validation, barcode, tampering | Skips face and deepfake services. |

Each response includes `scan_mode` and a UTC `created_at` timestamp. Skipped barcode or deepfake checks return explicit `status: "skipped"` or `status: "NOT_CHECKED"` blocks.

### Image quality pre-check

Before upload, the browser decodes the selected image into a canvas and measures actual sampled pixels: resolution, Laplacian variance for blur, mean luminance for brightness, luminance spread for contrast, image-shape orientation, and an estimated readability score derived from those measurements. The pre-check runs locally and is labelled as an estimate, not an OCR result. If the browser cannot decode the image, the UI reports `UNAVAILABLE`. The server still applies its own upload, type, dimension and pixel limits.

### Screening history

`GET /api/audit/runs` returns newest-first, allow-listed metadata from the SQLite audit index. Optional filters are `q` (screening ID substring, up to 128 characters), `risk_level` (`LOW`, `MEDIUM`, `HIGH`, `UNKNOWN`), `manual_review` (`true` or `false`), `date_from` and `date_to` (`YYYY-MM-DD` or ISO 8601, UTC). Invalid filters return HTTP 422. Search never reads OCR, fields, filenames, images or credentials. The History view shows screening ID, UTC timestamp, runtime mode, risk level and score, manual-review flag and signal statuses. Opening a record loads `/api/result/{id}` when its saved result JSON still exists; otherwise the UI reports that only audit metadata is available.

### Investigator reports

`GET /api/report/{id}?format=json` returns a structured report and `format=pdf` returns a multi-page PDF. Reports contain the screening ID, timestamp, runtime mode, scan mode, risk assessment, individual check results, evidence summary, available forensic image labels/routes, recommended action, limitations and the human-review disclaimer. The PDF writer uses only the Python standard library and Pillow, embeds available result images as JPEGs, and never includes local filesystem paths. Raw barcode payloads and raw OCR text are not copied into reports. Report endpoints use the same optional `X-API-Key` protection as other protected routes.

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

`GET /api/audit/runs?limit=50&offset=0` returns metadata newest first. `limit` must be between 1 and 200, and `offset` must be 0 or greater; invalid values return HTTP 422. The endpoint never returns files or OCR content. Schema initialization is automatic and idempotent, using Python's standard `sqlite3` module. If the database cannot be opened or written, the error is logged server-side and `/api/analyze` still returns its normal result. When `API_KEY` is configured, this route requires the same `X-API-Key` header as the other protected `/api/*` routes.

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

## Identity face-quality gate

Identity verification can reject low-quality face crops before feature construction and classification. Two optional environment settings control the gate: `IDENTITY_MIN_DETECTION_SCORE` (0 to 1, default `0.0`) and `IDENTITY_MIN_FACE_SIZE_PX` (non-negative, default `0`, measured as `min(bbox_width, bbox_height)`). Both default to disabled so existing behaviour and tests stay unchanged until calibrated defaults are approved. Invalid values fail at startup.

When a valid face is detected but fails a configured threshold, the response returns `status: LOW_QUALITY_FACE`, `decision: UNKNOWN`, `prediction: LOW QUALITY FACE`, null probabilities, detection scores, a `quality` block with thresholds, per-side detection score, bounding box, width, height, min-side size and failure reasons, plus an explanation that manual review or a better image is required. Risk assessment maps this state to `UNKNOWN` with manual review required (or `HIGH` when the document is also `TAMPERED`); it is never treated as a match or mismatch.

## Security and privacy

Uploads are streamed to disk in chunks and stopped as soon as the byte limit (default 10 MB, `MAX_UPLOAD_MB`) is exceeded, so an oversize body is never buffered in memory. `MAX_UPLOAD_MB` must be a whole number from 1 to 100; any other value, including a blank one, stops startup with an error that names the setting. `/api/health` reports the limit as `max_upload_bytes`, and the dashboard uses it for its own check and messages (10 MB until health has loaded). File signatures must match the declared JPEG/PNG/WebP type, and decoded dimensions and pixel count are checked before processing (defaults: `MAX_IMAGE_PIXELS=25000000`, `MAX_IMAGE_DIMENSION=10000`). Failed uploads return HTTP 413 (size), 415 (type or signature mismatch) or 422 (unreadable, truncated or over the dimension/pixel limit) and leave no partial file in `uploads/`. Valid files keep UUID names, original status codes and response shapes, are never executed, and are served only through controlled routes. Do not log OCR content. `scripts/cleanup_uploads.py` removes artifacts older than 24 hours; schedule it locally or with your deployment scheduler. Use environment variables from `.env.example` for deployment configuration.

### Optional API key protection

Set `API_KEY` in the environment to require a caller credential on protected `/api/*` routes. When `API_KEY` is unset or blank, the local demo behaviour is unchanged. When it is set, send `X-API-Key: <key>` on requests to `/api/analyze`, `/api/ocr`, `/api/tampering`, `/api/deepfake`, `/api/face-match`, `/api/v2/verify-identity`, `/api/train/evaluate`, `/api/result/{id}`, `/api/audit/runs`, `/api/report/{id}`, `/api/files/{filename}` and `/api/upload/{filename}`. A missing or wrong key returns HTTP 401 with the message `Invalid or missing API key.`. Comparisons are constant-time, and the key is never logged, echoed in responses, or written to stored results. Operational routes `/`, `/static/*`, `/demo/*`, `/api/health`, `/docs`, `/redoc` and `/openapi.json` stay reachable without a key. Swagger UI shows the `X-API-Key` header control for protected routes.

The dashboard sends the header when `window.PRAHARI_API_KEY` is set to a non-empty string before `frontend/js/app.js` loads. This is only a lightweight deployment gate: a key embedded in browser JavaScript is visible to every browser user. It is not user authentication or authorization. Production deployments need a server-side auth layer and must never commit a real key.

## Realistic demo specimens

The workbench demo cards are realistic synthetic FantasyID card images (`datasets/demo/fantasyid_*.jpg`, copied to `frontend/demo/`). They replace the older cartoon-style samples in the scenario list. FantasyID is a public CC BY 4.0 / CC0 research dataset with fictional personal data and realistic layouts and portraits; see `datasets/demo/ATTRIBUTION.md` for the exact rows, source links and changes. The legacy `demo_*.png` files stay as fixtures for existing tests.

The OCR field parser accepts common realistic label and date forms (for example `Date of Birth` followed by `15 Jan 1983`, or bilingual labels where the Latin value is on a later line). Identity comparison can select the largest dominant portrait when a document also shows a small ghost portrait; reference/selfie images must still contain exactly one face. These are real pipeline changes, not demo-only shortcuts. Tampering detection is still the ELA/tone heuristic and does not detect realistic printed face swaps or inpainting; the deepfake model remains unavailable on the free backend. A manipulated card is therefore flagged only when a mismatching reference face or a field/date inconsistency is found.

## Limitations and next steps

MRZ check digits only prove the OCR text is internally consistent. OCR errors, especially confused characters such as 0/O and 1/I, cause false check failures, so a failed MRZ check is a screening warning for manual review, never an authenticity verdict. Documents without a readable MRZ report `detected: false` and keep the existing behaviour.

The demo’s ELA-style overlay can be affected by ordinary recompression and must not be interpreted as proof. Without the optional AI stack and local model artifacts, deepfake classification and face matching return explicit unavailable statuses; they are never shown as passes. The browser quality pre-check is a technical estimate and does not replace OCR or human review. Future work: trained heatmap-capable models, calibrated thresholds, role-based access, encrypted storage, and formal bias/robustness evaluation.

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


### Analysis concurrency

Set `ANALYSIS_MAX_WORKERS=2` (default) to control the dedicated analysis thread pool per server process. Use a positive integer. Upload disk writes, decoding and analysis run off the event loop. A semaphore prevents more than this many submitted jobs; waiting HTTP requests can still retain upload buffers, so configure ingress request/concurrency limits as well. Cancellation does not release a worker slot until its thread finishes. Shared OCR, face and deepfake model calls are serialized conservatively pending thread-safety validation. Start with one Uvicorn process and one or two analysis workers; additional processes duplicate model memory and multiply capacity. OpenCV, ONNX and PyTorch may use their own native threads. Measure resource use before increasing concurrency.

Run `pytest -q -s tests/test_concurrency.py` to measure health latency with two synthetic blocking analysis jobs. This is a scheduling regression test, not a real-model throughput benchmark.


### Barcode screening

The analysis response includes a `barcode` block. OpenCV decodes QR codes; install the optional `zxing-cpp` package (`pip install zxing-cpp`) for PDF417 and Code 128. Wheels are available for common platforms; source builds require a C++ toolchain. Missing optional support is reported separately as unavailable, while QR remains usable. A blank image reports not_detected. The service tries at most eight grayscale/rotation/scale variants with a two-second cooperative deadline checked between native calls (not a hard timeout). Raw payloads are returned in the immediate authenticated analysis response but omitted from saved result JSON. Comparison supports standalone identifier payloads, not arbitrary structured document formats. A mismatch is a manual-review warning, not an authenticity determination. No code or a match does not establish authenticity.

Run `python -m pytest tests/test_barcode_service.py` for synthetic QR tests.


### Localized compression evidence

The existing global ELA estimate and verdict remain unchanged. Local evidence uses mean grayscale absolute JPEG recompression error per 32×32 block (partial edge blocks use their actual pixel count). Blocks exceeding median + max(3, 4 × 1.4826 × MAD) are grouped using eight-neighbor connectivity. Up to five boxes are ranked by strength: the peak block mean minus the median, divided by 18 and clipped to [0, 1], with ties ordered by top then left coordinate. Strength is a heuristic, not a calibrated probability. Coordinates are zero-based image pixels, with width and height extending to an exclusive end. White numbered outlines mark the regions on the existing heatmap. A low global estimate can coexist with local anomalies.

JPEG resaving, screenshots, resizing, scan noise and ordinary texture can create false positives; uniform or consistently recompressed edits can be missed. These cues are not proof of manipulation. The generated-image runtime test prints elapsed time for a 2000×2000 image; measured results must be recorded after execution.

## Frontend deployment and backend requirement

`wrangler.jsonc` serves the `frontend/` directory as static assets with an empty `previews` block for Cloudflare preview builds. The synthetic demo images are copied into `frontend/demo/` so the same relative `/demo/...` routes work on a static host and on FastAPI.

**Cloudflare Pages/Workers static assets cannot run the Python FastAPI backend.** A frontend-only deployment can show the interface, but upload, screening, history and report requests need a reachable FastAPI service. Choose one of these deployment options:

1. **Serve the full application from FastAPI** (simplest): deploy the Docker image or a Uvicorn process behind HTTPS. FastAPI serves `/`, `/css`, `/js`, `/demo`, and `/api/*` from the same origin, so no frontend configuration is needed.
2. **Static frontend plus separate backend**: deploy FastAPI separately, then set the backend origin before `frontend/js/app.js` loads, for example in `frontend/index.html`:

   ```html
   <script>window.PRAHARI_API_BASE = 'https://api.example.org';</script>
   <script src="/js/helpers.js"></script>
   <script src="/js/app.js"></script>
   ```

   Add the static site origin to the backend CORS policy. The backend default allows only `http://127.0.0.1:8000` and `http://localhost:8000`; set `CORS_ORIGINS` to the exact production origin. If the backend uses `API_KEY`, set `window.PRAHARI_API_KEY` the same way, but remember that any key in browser JavaScript is public and is only a deployment gate, not user authentication.

A frontend-only Cloudflare deployment cannot provide screening history, report generation, or persistent uploads. No frontend code fakes these services when the backend is unreachable.

## Production deployment: Vercel + FastAPI on Render

Do not deploy the static frontend alone and assume that it also deploys the
Python backend. The production layout keeps the API on FastAPI and serves the
static frontend with a small same-origin API proxy.

Live URLs for this repository:

- Frontend (workbench): `https://prahari-workbench.vercel.app`
- Backend (workbench): `https://prahari-workbench-api.onrender.com`
- Legacy deployment (left unchanged): frontend `https://prahari-ai.vercel.app`, backend `https://prahari-api.onrender.com`

The workbench deployment currently runs with `DEMO_MODE=true`. The health endpoint reports which optional engines are available; the heuristic tampering, validation and report workflows run in the backend, while unavailable OCR, face-match and deepfake models are reported explicitly and never replaced with fake passes.

### Architecture

1. **FastAPI backend on Render** using `render.yaml` or a Python web service.
   - Repository: `ShubhiySharma/prahari-ai-fake-identity-document-screening-system`
   - Branch: `main`
   - Build command: `python -m pip install -r requirements.txt`
   - Start command: `uvicorn backend.main:app --host 0.0.0.0 --port $PORT`
   - Health check path: `/api/health`
   - Python version: 3.11.11
2. **Vercel** serves `frontend/` and runs the `api/proxy.mjs` function.
   `vercel.json` routes `/api/*` to the function, keeps the original request
   path, and the function forwards the request to Render with the API key from
   Vercel environment variables. The browser never sees the key, and no browser
   CORS preflight is needed.

### Vercel configuration

- Framework preset: Other (`vercel.json` sets `framework: null`)
- Build command: `node scripts/build_frontend_config.mjs`
- Output directory: `frontend`
- Function: `api/proxy.mjs` (detected from the root `api/` directory)
- Environment variables:
  - `PRAHARI_BACKEND_URL` = `https://prahari-workbench-api.onrender.com`
  - `PRAHARI_API_KEY` = the same value as the Render `API_KEY`, stored as a secret

Leave `PRAHARI_API_BASE` unset for the Vercel proxy. The build script then
writes an empty same-origin value, so the browser calls `/api/*` on Vercel.

### Cloudflare Pages alternative

**Cloudflare Pages** can serve the same `frontend/` directory with the
`/functions/api/[[path]].js` proxy instead of Vercel. That proxy forwards
`/api/*` to Render and injects the API key from a Pages secret.

### Backend environment variables

Set these in Render:

| Variable | Value |
|---|---|
| `DEMO_MODE` | `true` for the current demo/core-only deployment |
| `MAX_UPLOAD_MB` | `10` (a whole number from 1 to 100; anything else fails startup) |
| `API_KEY` | A generated secret, for example `openssl rand -hex 32` |
| `CORS_ORIGINS` | The exact frontend origin, for example `https://prahari-workbench.vercel.app` |
| `DATA_DIR` | Only when using a persistent volume, for example `/var/data` |

`DATA_DIR` moves uploads, results and `audit.sqlite` together. Without it, the
backend uses the project `uploads/` and `results/` directories. `AUDIT_DB_PATH`
may be left unset so it follows `DATA_DIR`.

### Cloudflare Pages configuration

- Production branch: `main`
- Build command: `node scripts/build_frontend_config.mjs`
- Build output directory: `frontend`
- Functions directory: repository root `functions/` (Pages detects it automatically)
- Runtime environment variables:
  - `PRAHARI_BACKEND_URL` = the Render service URL, for example `https://prahari-workbench-api.onrender.com`
  - `PRAHARI_API_KEY` = the same value as backend `API_KEY`, stored as a secret

Leave `PRAHARI_API_BASE` unset for the Pages proxy. `scripts/build_frontend_config.mjs`
then writes an empty same-origin value, so the browser calls `/api/*` on Pages.

### Direct browser access alternative

If you call the backend directly from the browser, set the Pages build variable
`PRAHARI_API_BASE` to the Render URL and set backend `CORS_ORIGINS` to the exact
Pages origin. Do not put `API_KEY` in `frontend/js/config.js` or any committed
file: a key in browser JavaScript is public. Use the Pages proxy for a real
deployment gate.

### Storage caveat

Render's free web service has an ephemeral filesystem and spins down after
15 minutes without inbound traffic. Uploads, results, history and reports work
while the instance is awake, but they are lost after a spin-down, restart or
redeploy. For durable production history, attach a Render persistent disk, set
`DATA_DIR=/var/data`, and use a paid Render plan. A free tier is suitable for
demos and testing, not for durable evidence retention.
