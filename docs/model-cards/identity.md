# Model card: identity and document tampering

Status: template. Measured fields are filled only by running the evaluation
command below on a real checkpoint and dataset. Until then they read
`not measured`.

## Purpose

Screening cue for synthetic identity documents and document manipulation
(text alteration, photo replacement, copy-move, erasure, recompression). Output
is a probability that a document is manipulated. It is not proof of
authenticity and does not replace trained human review.

## Data source

- Source: not measured
- Licence and provenance: not measured
- Privacy: use legally appropriate public research data and synthetic documents
  only. Never upload real identity documents.

## Split rule

- Split by `source_id`, so a document and all of its variants stay in one split.
- The harness asserts that no `source_id` appears in more than one split and
  fails loudly if one does.
- Split sizes and source counts: not measured

## How to reproduce

```bash
python -m evaluation.evaluate_identity --data path/to/identity.csv --out reports/
```

The dataset is a CSV or JSON file with columns `source_id`, `label`, `category`
and optional `score`, `path`, `split`. Use `--seen-categories` to report seen and
unseen manipulation categories separately. The command writes
`reports/identity_evaluation.json` and `reports/identity_evaluation.csv`, each
recorded with the command that produced it and the dataset path and SHA-256.

## Measured metrics

| Subset | Accuracy | Precision | Recall | F1 | ROC AUC | Support |
|---|---|---|---|---|---|---|
| Overall | not measured | not measured | not measured | not measured | not measured | not measured |
| Seen categories | not measured | not measured | not measured | not measured | not measured | not measured |
| Unseen categories | not measured | not measured | not measured | not measured | not measured | not measured |

Confusion matrix (overall): not measured

## Threshold

- Decision threshold: not measured (the harness default is 0.5 until calibrated)

## Input quality gate

- `IDENTITY_MIN_DETECTION_SCORE` (default `0.0`, disabled) rejects faces below a minimum detector confidence.
- `IDENTITY_MIN_FACE_SIZE_PX` (default `0`, disabled) rejects faces whose crop is smaller than the limit, measured as `min(bbox_width, bbox_height)`.
- Failing either gate returns `status: LOW_QUALITY_FACE`, `decision: UNKNOWN` and null probabilities. It is never classified as `MATCH` or `MISMATCH`, and risk assessment requires manual review (or `HIGH` when tampering is also detected).
- Defaults are disabled for backward compatibility and are configuration values, not calibrated accuracy claims.

## Known limits

- No trained checkpoint is published in this repository, so no number here can
  be reproduced from a clean clone yet.
- Synthetic-data results are not real-world performance.
- Recompression and ordinary editing can look like tampering.
- Per-category metrics on small categories are unstable; always read the support
  column.
