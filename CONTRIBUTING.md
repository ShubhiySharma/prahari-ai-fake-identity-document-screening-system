# Contributing to Prahari (AI Fake Identity & Document Screening)

Thank you for your interest. This repository is a research prototype that screens **synthetic/demo** identity documents. Every output is a screening cue for a human reviewer. Nothing here is a legal or government verification decision.

We welcome contributions for **Winter of Code Social (WOCS) 2026** and from any other contributor. This document explains how to work here.

> This repository is not an official government system and does not have access to UIDAI or any government database. Never upload or commit a real identity document.

---

## 1. What the project does

The application has four parts:

1. **Document intake** — a FastAPI upload endpoint validates type and size, stores the file with a random name, and keeps the original unchanged.
2. **Static document checks** — image preprocessing, OCR field extraction, rule validation, and an Error Level Analysis (ELA) style compression signal with a visual overlay.
3. **Biometric checks** — a face detector, an ArcFace-style identity comparison (document portrait versus selfie), and an optional deepfake classifier.
4. **Explainable risk** — a transparent point-based risk score with reasons, per-signal evidence, a summary explanation and a recommended action, plus a single-page dashboard.

The code never executes submitted files. It only decodes and analyses images.

## 2. Prerequisites

| Tool | Version | Why |
|---|---|---|
| Python | 3.11 or newer | Backend runtime |
| pip | current | Dependency install |
| Git | current | Branch and commit workflow |
| Docker | optional | Container demo |
| EasyOCR | optional | Real OCR instead of the graceful "OCR unavailable" result |
| InsightFace + model files | optional | Face match and deepfake paths |

A clean clone runs the API and the core rules tests without the optional AI packages.

## 3. Setup

### Windows (PowerShell)

```powershell
git clone https://github.com/<your-account>/ai-fake-identity-document-screening.git
cd ai-fake-identity-document-screening
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python scripts/generate_demo_dataset.py
uvicorn backend.main:app --reload
```

Open <http://127.0.0.1:8000>. API docs are at <http://127.0.0.1:8000/docs>.

### Linux / macOS

```bash
git clone https://github.com/<your-account>/ai-fake-identity-document-screening.git
cd ai-fake-identity-document-screening
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python scripts/generate_demo_dataset.py
uvicorn backend.main:app --reload
```

### Configuration

Copy `.env.example` to `.env` if you need to change defaults. Settings currently read by the code:

- `MAX_UPLOAD_MB` — upload size limit, a whole number from 1 to 100 (default 10). Any other value fails startup.
- `DEMO_MODE` — declared, but not yet used by the API (tracked in issue #5).
- `DEEPFAKE_MODEL_ID` — Hugging Face checkpoint id for the deepfake adapter.
- `HF_HOME` — cache directory for downloaded model files.

Do not commit `.env`, model weights, downloaded datasets, or anything in `uploads/` and `results/`.

### Docker (optional)

```bash
docker compose up --build
```

## 4. Repository structure

```text
backend/
  main.py                  FastAPI app, routes, upload handling, file serving
  core/config.py           Paths and environment settings
  schemas/results.py       AnalysisResponse response model
  services/
    preprocessing.py       Resize, CLAHE contrast, denoise (analysis copy only)
    ocr_service.py         EasyOCR adapter and regex field extraction
    validation.py          Required-field, date and identifier rules
    forensics.py           ELA-style compression signal and overlay
    deepfake_model.py      Optional ViT checkpoint adapter
    deepfake_service.py    Face detection plus deepfake prediction wrapper
    identity_v2_service.py InsightFace embeddings and identity comparison
    explanation_service.py Human-readable explanations per signal
    risk.py                Point-based risk score and evidence breakdown
frontend/
  index.html               Single-page dashboard
  js/app.js                Upload flow, rendering, export
  css/style.css            Styles
tests/                     Pytest suite
scripts/                   Dataset generation, training, evaluation, cleanup
datasets/demo/             Synthetic specimen images (safe to share)
```

Two behaviours to keep in mind:

- Optional engines fail soft. Missing OCR, face model or checkpoint produces an explicit `unavailable` status, never a fake prediction.
- The risk score is an engineering screening total, not a probability of fraud.

## 5. Mandatory approval before coding

**Do not start implementation until a maintainer has explicitly approved your proposal and assigned the issue to you.** A comment saying "I want to work on this", a claim command, or an open pull request is not approval.

1. **Star the repository first:** visit the Prahari repository and click **Star**. Mention in your issue comment that you have starred it. This is a community request; GitHub does not provide a reliable contributor-facing gate in this workflow to enforce or automatically verify stars.
2. Open the [issue tracker](https://github.com/ShubhiySharma/prahari-ai-fake-identity-document-screening-system/issues), filter by `wocs` and the relevant difficulty label, and read the entire issue.
3. Before writing code, comment on the issue with a concrete implementation proposal. Include:
   - the problem you understand and your proposed solution;
   - the files/modules you expect to change;
   - tests or validation you will add/run;
   - risks, compatibility concerns, or dependencies;
   - confirmation that you starred the repository.
4. **Wait for explicit maintainer approval and assignment.** Do not code, push commits, or open a PR before both are given. The maintainer may ask questions, request a revised plan, approve another contributor first, or decline the proposal.
5. Only after approval and assignment, create a branch from the latest `main` and implement the approved scope. If the scope changes materially, ask again before proceeding.
6. If you cannot finish, tell the maintainer promptly so the assignment can be released.

**Unapproved work:** PRs submitted without prior approval and assignment may be closed without review or merged. Opening a PR does not retroactively grant permission.

Use one issue per pull request. If you find a bug that no issue covers, open a bug report first and wait for approval before coding.

## 6. Fork, branch, and commit

```bash
# 1. Fork on GitHub, then clone your fork and add the upstream repository
git clone https://github.com/<your-account>/ai-fake-identity-document-screening.git
cd ai-fake-identity-document-screening
git remote add upstream https://github.com/ShubhiySharma/ai-fake-identity-document-screening.git

# 2. Start from the latest main
git fetch upstream
git checkout -b fix/ocr-error-messages upstream/main
```

### Branch names

Use `type/short-description` in lower case with hyphens:

| Type | Example |
|---|---|
| `docs` | `docs/contributing-guide` |
| `fix` | `fix/exif-orientation` |
| `feat` | `feat/mrz-check-digits` |
| `test` | `test/api-contract` |
| `ci` | `ci/github-actions` |
| `refactor` | `refactor/risk-weights` |

### Commit messages

Use Conventional Commits: `type(scope): short imperative summary`.

Examples:

```text
docs: add contributor guide and community templates
fix(api): return stable codes instead of exception text
test(risk): cover multiple-face scoring
```

Keep the subject under 72 characters. Put the reason for the change in the body. Do not mix unrelated changes in one commit.

## 7. Coding standards

- Python 3.11, PEP 8, four-space indentation, type hints on public functions.
- Keep the service boundaries: routes in `backend/main.py`, logic in `backend/services/`.
- Optional dependencies stay optional. A missing package must produce a documented `unavailable` result, not a crash and not a fabricated value.
- Never run, execute or evaluate uploaded files. Image decoding and static analysis only.
- Never invent a probability, a metric, a benchmark or a test result.
- Keep the disclaimer text. Screening output is not a legal determination.
- Prefer small functions with docstrings over long inline blocks.
- Frontend code is plain JavaScript; keep it readable and escape every interpolated value.
- No new dependency without a short justification in the pull request.

### Data and privacy rules

These rules are strict:

- Use only synthetic or generated test data. `scripts/generate_demo_dataset.py` creates safe specimens.
- Never commit a real identity document, passport, Aadhaar card, driving licence, selfie, or any personal data.
- Never log OCR text or upload content.
- Never commit secrets, tokens, `.env` files, private keys or credentials.
- Keep model weights and large datasets out of the repository; they are git-ignored on purpose.
- Do not add a fixture that impersonates a real person.

## 8. Run the tests

Install the test dependency if it is missing:

```bash
pip install pytest
```

Focused checks that do not need model files:

```bash
python -m pytest tests/test_risk.py -v
python -m pytest tests/test_deepfake_model.py -v
```

Known state at this commit:

- `python -m pytest tests/` currently stops during collection because `joblib` and `torch` are not installed by `requirements.txt` (issue #1) and because optional model artifacts are missing (issue #9).
- `tests/test_identity_v2_pipeline.py` and `tests/test_no_face_regression.py` need git-ignored datasets and model files.
- `tests/test_api.py::test_full_demo_analysis` needs `scripts/generate_demo_dataset.py` to have run and the optional AI packages.

Do not weaken or delete a failing test to make the suite green. Fix the cause, or explain clearly why the test cannot run in your environment.

## 9. Submit a pull request

Only submit a PR after the maintainer has approved your proposal and assigned the issue to you. The PR must implement the approved scope; ask before expanding it.

1. Push your approved branch to your fork.
2. Open the pull request against `main` of this repository.
3. Fill in the pull request template: what changed, why, which issue it closes (`Closes #12`), the exact commands you ran, the results, and the limits of what you verified.
4. Attach a screenshot for a visible UI change.
5. Keep the pull request focused. Rebase on `upstream/main` if `main` moves.

## 10. Review expectations

PRs created before explicit approval and issue assignment are not eligible for review or merge and may be closed. Maintainers can prioritize contributors based on proposal quality, issue fit, and available capacity.

- A maintainer reviews for correctness, scope, safety and tests.
- Two things end a review quickly: a fabricated result, and committed sensitive data.
- Expect change requests. Reply to each point or push a fix.
- A pull request that changes behaviour without a test is usually sent back.
- Do not force-push a branch that is under review without a note.

## 11. Guidance by difficulty

### Level 1 — beginner

Documentation corrections, a small validation rule, one unit test module, or a narrow bug fix. Read the issue's "Relevant files" list and change only those. Ask for help early. A good first pull request is small and fully tested.

### Level 2 — intermediate

API behaviour, a new test suite, a frontend state, or a contained computer-vision step. Expect to touch two or three modules and to add tests for both the success and the failure path. State clearly what you measured.

### Level 3 — advanced

OCR or forensic algorithms, model evaluation, concurrency, or an API contract change. Discuss the design in the issue before you write code. Include a short design note in the pull request, the measured effect, and the known limits. Do not claim an accuracy improvement you did not measure.

## 12. Questions

Open a GitHub issue with the `question` label. Use the issue tracker rather than private messages so that other contributors can read the answer.
