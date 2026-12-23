# Evaluation harness

Reproducible evaluation for the identity/tampering and deepfake models. The
default precomputed-score path runs without a private dataset, GPU, or optional
AI packages and depends only on the Python standard library.

## Commands

```bash
python -m evaluation.evaluate_identity --help
python -m evaluation.evaluate_deepfake --help
```

## Input

A CSV or JSON dataset with one row per item:

| Column | Required | Meaning |
|---|---|---|
| `source_id` | yes | document or subject id; the split is made on it |
| `label` | yes | `0`/`1`, or `genuine`/`manipulated`, `real`/`fake` |
| `category` | yes | manipulation category, for example `text`, `face_swap` |
| `score` | no | model score in `[0, 1]` for the manipulated class |
| `path` | no | image path, used by model-backed scorers |
| `split` | no | `train`/`validation`/`test`; without it all sources go to `test` |

## Scorers

The default scorer is `precomputed`: the harness reads the dataset `score`
column and never loads a model. Pass `--scorer deepfake` to run the existing
deepfake adapter over each record's `path` and use the adapter's
`manipulation_probability_estimate` (the manipulated/synthetic class
probability) as the score:

```bash
python -m evaluation.evaluate_deepfake --data path/to/faces.csv --scorer deepfake --out reports/
```

This optional mode needs the packages in `requirements-ai.txt` (PyTorch,
transformers and InsightFace) and a configured `DEEPFAKE_MODEL_ID` checkpoint.
It is manual/optional; tests and CI do not download weights or require those
packages. If the scorer cannot load at all (for example missing packages or an
unset model ID), the command exits with a nonzero status and an actionable
message.

Records without a path, a missing/unreadable image, no detected face, or an
unavailable model produce no score. They are listed in the report under
`unscored` with a reason, counted as `unscored_items`, and excluded from metric
calculations. No score is fabricated and no metric is filled with zeros.

The scorer interface lives in `evaluation/scorers.py`: implement `name`,
`provenance()`, `prepare()` and `score(record, base_dir)` and register it in
`_SCORERS` to add future identity or tampering scorers without changing the
harness. Model imports must stay lazy inside the scorer.

## Output

`--out` (default `reports/`) receives `<model>_evaluation.json` and
`<model>_evaluation.csv`. The JSON holds the exact command, the dataset path and
SHA-256, the split summary, scorer provenance (`scorer.name` and `model` when
available), unscored counts/by-reason/records, and the metric values for the
overall, seen and unseen subsets and for each category. The CSV includes the
`scorer` name, `scorer_model` provenance, and `unscored_items` count alongside the
existing metric columns.

## Guarantees

- The split is per `source_id` and an overlap raises an error instead of
  silently leaking a document or subject across splits.
- No metric is invented. Without scores the report says metrics are not
  measured; ROC AUC is `null` when only one class is present.
- Metrics come from `evaluation/metrics.py`, which is unit-tested against
  hand-computed values in `tests/test_metrics.py`.
