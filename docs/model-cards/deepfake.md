# Model card: deepfake face manipulation

Status: template. Measured fields are filled only by running the evaluation
command below on a real checkpoint and dataset. Until then they read
`not measured`.

## Purpose

Screening cue for manipulated or synthetic face images in identity documents and
selfies. Output is a probability that a face is manipulated. It is not proof of
authenticity and does not replace trained human review.

## Data source

- Source: not measured
- Licence and provenance: not measured
- Privacy: use legally appropriate public research data and consented faces
  only. Never upload real identity documents.

## Split rule

- Split by `source_id`, so a subject and all of its variants stay in one split.
- The harness asserts that no `source_id` appears in more than one split and
  fails loudly if one does.
- Split sizes and source counts: not measured

## How to reproduce

```bash
python -m evaluation.evaluate_deepfake --data path/to/faces.csv --out reports/
```

The dataset is a CSV or JSON file with columns `source_id`, `label`, `category`
and optional `score`, `path`, `split`. Use `--seen-categories` to report seen and
unseen manipulation categories separately. The command writes
`reports/deepfake_evaluation.json` and `reports/deepfake_evaluation.csv`, each
recorded with the command that produced it and the dataset path and SHA-256.

To score images with the repository deepfake adapter instead of a precomputed
`score` column:

```bash
python -m evaluation.evaluate_deepfake --data path/to/faces.csv --scorer deepfake --out reports/
```

This mode is optional and manual: it needs the `requirements-ai.txt` packages
and a configured `DEEPFAKE_MODEL_ID` checkpoint, and it never downloads weights
in tests or CI. The score is the adapter's manipulated/synthetic class
probability. Rows with a missing path, unreadable image, no detected face or an
unavailable model are reported as unscored with a reason and excluded from
metrics; the report records the scorer and model provenance plus unscored
counts. No score or metric is invented for missing artifacts.

## Measured metrics

| Subset | Accuracy | Precision | Recall | F1 | ROC AUC | Support |
|---|---|---|---|---|---|---|
| Overall | not measured | not measured | not measured | not measured | not measured | not measured |
| Seen categories | not measured | not measured | not measured | not measured | not measured | not measured |
| Unseen categories | not measured | not measured | not measured | not measured | not measured | not measured |

Confusion matrix (overall): not measured

## Threshold

- Decision threshold: not measured (the harness default is 0.5 until calibrated)

## Known limits

- No trained checkpoint is published in this repository, so no number here can
  be reproduced from a clean clone yet.
- Cross-dataset generalisation to new generators is unknown.
- Face detection failures are not the same as a genuine face; they are excluded
  from scoring, not counted as correct.
- Per-category metrics on small categories are unstable; always read the support
  column.
