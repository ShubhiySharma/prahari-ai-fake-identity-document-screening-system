"""Evaluate the deepfake / face-manipulation model.

Usage:
    python -m evaluation.evaluate_deepfake --data path/to/faces.csv --out reports/

The dataset needs columns ``source_id``, ``label`` and ``category``; ``score``,
``path`` and ``split`` are optional. The split is made by ``source_id`` and its
overlap is asserted. Metrics are written to JSON and CSV under ``--out``.

By default the harness reads the precomputed ``score`` column. Pass
``--scorer deepfake`` to run the optional deepfake adapter over each record's
``path`` instead; records that cannot be scored are reported as unscored and
excluded from metrics. That mode needs ``requirements-ai.txt`` and a configured
checkpoint.
"""
from __future__ import annotations

from evaluation.harness import run

DESCRIPTION = (
    "Evaluate the deepfake / face-manipulation model on a labelled dataset. "
    "The split is made by source_id so a subject and its variants never cross it."
)


def main(argv: list[str] | None = None) -> int:
    return run("deepfake", DESCRIPTION, argv)


if __name__ == "__main__":
    raise SystemExit(main())
