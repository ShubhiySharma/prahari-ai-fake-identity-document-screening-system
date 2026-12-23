"""Shared plumbing for the identity and deepfake evaluation entry points.

A dataset is a CSV or JSON file with one row per item and these columns:

    source_id          document or subject identifier; all variants of a source
                       must share it, because the split is made on it
    label              0/1, or "genuine"/"manipulated" (identity) or
                       "real"/"fake" (deepfake); 1 means manipulated
    category           manipulation category, for example "text" or "face_swap"
    score              optional model score in [0, 1] for the manipulated class
    path               optional image path, for reference only
    split              optional "train"/"validation"/"test"; when absent the
                       split is derived from source_id

By default every source goes to the test split. To report seen and unseen
manipulation categories separately, mark categories in the dataset as seen by
passing ``--seen-categories``; rows whose category is not listed are reported as
unseen. No metric is invented: a metric that needs a score or a second class is
reported as ``null`` when the data cannot support it.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterable

from evaluation import scorers
from evaluation.metrics import classification_metrics

ROOT = Path(__file__).resolve().parents[1]
REPORTS_DIR = ROOT / "reports"

GENERIC_LABELS = {
    "genuine": 0,
    "real": 0,
    "authentic": 0,
    "bona_fide": 0,
    "bonafide": 0,
    "manipulated": 1,
    "tampered": 1,
    "fake": 1,
    "deepfake": 1,
    "spoof": 1,
    "synthetic": 1,
}

REQUIRED_COLUMNS = ("source_id", "label", "category")


class SplitOverlapError(ValueError):
    """Raised when a source_id appears in more than one split."""


@dataclass
class Record:
    source_id: str
    label: int
    category: str
    score: float | None = None
    path: str | None = None
    split: str | None = None


@dataclass
class Dataset:
    path: Path
    sha256: str
    records: list[Record] = field(default_factory=list)


def parse_label(value: Any) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        if int(value) not in (0, 1):
            raise ValueError(f"numeric labels must be 0 or 1, got {value!r}")
        return int(value)
    key = str(value).strip().casefold()
    if key in ("0", "1"):
        return int(key)
    if key in GENERIC_LABELS:
        return GENERIC_LABELS[key]
    raise ValueError(f"unrecognised label {value!r}")


def _read_rows(path: Path) -> list[dict[str, Any]]:
    suffix = path.suffix.casefold()
    if suffix == ".csv":
        with path.open(newline="", encoding="utf-8") as handle:
            return [dict(row) for row in csv.DictReader(handle)]
    if suffix == ".json":
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, dict):
            payload = payload.get("items", payload.get("records", []))
        if not isinstance(payload, list):
            raise ValueError("JSON dataset must be a list or an object with an 'items' list")
        return [dict(item) for item in payload]
    raise ValueError(f"unsupported dataset format {path.suffix!r}; use .csv or .json")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_dataset(path: Path) -> Dataset:
    if not path.is_file():
        raise FileNotFoundError(f"dataset not found: {path}")

    rows = _read_rows(path)
    if not rows:
        raise ValueError(f"dataset is empty: {path}")

    missing = [column for column in REQUIRED_COLUMNS if column not in rows[0]]
    if missing:
        raise ValueError(f"dataset is missing required columns: {', '.join(missing)}")

    records: list[Record] = []
    for line_number, row in enumerate(rows, start=2):
        source_id = str(row["source_id"]).strip()
        if not source_id:
            raise ValueError(f"row {line_number}: source_id is empty")
        score_raw = row.get("score")
        score = None
        if score_raw not in (None, ""):
            score = float(score_raw)
            if not 0.0 <= score <= 1.0:
                raise ValueError(f"row {line_number}: score must be in [0, 1], got {score}")
        split = row.get("split")
        records.append(
            Record(
                source_id=source_id,
                label=parse_label(row["label"]),
                category=str(row["category"]).strip(),
                score=score,
                path=str(row["path"]) if row.get("path") else None,
                split=str(split).strip() if split not in (None, "") else None,
            )
        )

    return Dataset(path=path, sha256=file_sha256(path), records=records)


def source_groups(records: Iterable[Record]) -> dict[str, list[Record]]:
    groups: dict[str, list[Record]] = {}
    for record in records:
        groups.setdefault(record.source_id, []).append(record)
    return groups


def assert_no_source_overlap(splits: dict[str, Iterable[Record]]) -> None:
    """Fail loudly if one source_id lands in more than one split."""
    seen: dict[str, str] = {}
    overlaps: dict[str, list[str]] = {}
    for name, records in splits.items():
        for source_id in source_groups(records):
            if source_id in seen and seen[source_id] != name:
                overlaps.setdefault(source_id, [seen[source_id]]).append(name)
            else:
                seen[source_id] = name
    if overlaps:
        details = "; ".join(
            f"{source_id} in {', '.join(names)}" for source_id, names in sorted(overlaps.items())
        )
        raise SplitOverlapError(f"source_id appears in more than one split: {details}")


def resolve_splits(records: list[Record]) -> dict[str, list[Record]]:
    """Assign each source to one split and verify there is no overlap."""
    labelled = [record for record in records if record.split]
    if labelled:
        splits: dict[str, list[Record]] = {}
        for record in records:
            name = record.split or "test"
            splits.setdefault(name, []).append(record)
    else:
        splits = {"test": list(records)}
    assert_no_source_overlap(splits)
    return splits


def evaluate_records(
    records: list[Record],
    seen_categories: Iterable[str] = (),
    threshold: float = 0.5,
) -> dict[str, Any]:
    """Metrics overall and for seen / unseen categories.

    A record with a score is predicted manipulated when ``score >= threshold``.
    A record without a score has no prediction and is counted only in the
    support, never guessed.
    """
    seen = {category.casefold() for category in seen_categories}

    def subset(rows: list[Record]) -> dict[str, Any]:
        scored = [row for row in rows if row.score is not None]
        result: dict[str, Any] = {
            "items": len(rows),
            "scored_items": len(scored),
            "unscored_items": len(rows) - len(scored),
            "metrics": None,
        }
        if not scored:
            result["note"] = "no scores provided; metrics not measured"
            return result
        y_true = [row.label for row in scored]
        y_scores = [row.score for row in scored]
        y_pred = [1 if score >= threshold else 0 for score in y_scores]
        result["metrics"] = classification_metrics(y_true, y_pred, y_scores)
        return result

    seen_rows = [row for row in records if row.category.casefold() in seen]
    unseen_rows = [row for row in records if row.category.casefold() not in seen]

    return {
        "threshold": threshold,
        "overall": subset(records),
        "seen_categories": sorted({row.category for row in seen_rows}),
        "unseen_categories": sorted({row.category for row in unseen_rows}),
        "seen": subset(seen_rows),
        "unseen": subset(unseen_rows),
    }


def write_reports(
    report: dict[str, Any],
    out_dir: Path,
) -> tuple[Path, Path]:
    """Write the JSON report and the per-category CSV summary."""
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"{report['model']}_evaluation.json"
    csv_path = out_dir / f"{report['model']}_evaluation.csv"

    json_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    scorer_meta = report.get("scorer") or {}
    scorer_name = scorer_meta.get("name", "")
    scorer_model = scorer_meta.get("model") or ""

    def csv_row(prefix: list[Any], subset: dict[str, Any]) -> list[Any]:
        metrics = subset["metrics"] or {}
        return [
            *prefix,
            subset["items"],
            subset["scored_items"],
            metrics.get("accuracy"),
            metrics.get("precision"),
            metrics.get("recall"),
            metrics.get("f1"),
            metrics.get("roc_auc"),
            scorer_name,
            subset.get("unscored_items", subset["items"] - subset["scored_items"]),
            scorer_model,
        ]

    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["subset", "category", "items", "scored_items", "accuracy", "precision",
             "recall", "f1", "roc_auc", "scorer", "unscored_items", "scorer_model"]
        )
        for subset_name in ("overall", "seen", "unseen"):
            writer.writerow(csv_row([subset_name, ""], report["subsets"][subset_name]))
        for category, subset in sorted(report["per_category"].items()):
            writer.writerow(csv_row(["category", category], subset))
    return json_path, csv_path


def build_report(
    model: str,
    dataset: Dataset,
    command: str,
    seen_categories: Iterable[str],
    threshold: float,
    scorer: scorers.Scorer | None = None,
) -> dict[str, Any]:
    if scorer is None:
        scorer = scorers.PrecomputedScorer()
    splits = resolve_splits(dataset.records)
    test_records = splits.get("test", [])
    if not test_records:
        raise ValueError("dataset has no records in the test split")

    base_dir = dataset.path.parent
    scored_records: list[Record] = []
    unscored_records: list[dict[str, str]] = []
    for record in test_records:
        outcome = scorer.score(record, base_dir)
        if outcome.score is None:
            scored_records.append(replace(record, score=None))
            unscored_records.append(
                {
                    "source_id": record.source_id,
                    "category": record.category,
                    "reason": outcome.reason or "unscored",
                }
            )
        else:
            scored_records.append(replace(record, score=float(outcome.score)))
    test_records = scored_records

    evaluation = evaluate_records(test_records, seen_categories, threshold)

    per_category: dict[str, Any] = {}
    for category in sorted({row.category for row in test_records}):
        rows = [row for row in test_records if row.category == category]
        per_category[category] = evaluate_records(rows, seen_categories, threshold)["overall"]

    by_reason: dict[str, int] = {}
    for item in unscored_records:
        by_reason[item["reason"]] = by_reason.get(item["reason"], 0) + 1

    return {
        "model": model,
        "command": command,
        "scorer": scorer.provenance(),
        "data": {
            "path": str(dataset.path),
            "sha256": dataset.sha256,
        },
        "split": {
            "rule": "source_id",
            "sizes": {name: len(rows) for name, rows in sorted(splits.items())},
            "sources": {name: len(source_groups(rows)) for name, rows in sorted(splits.items())},
            "overlap_check": "passed",
        },
        "unscored": {
            "items": len(unscored_records),
            "by_reason": dict(sorted(by_reason.items())),
            "records": unscored_records,
        },
        "subsets": evaluation,
        "per_category": per_category,
    }


def build_parser(model: str, description: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=f"python -m evaluation.evaluate_{model}",
        description=description,
        epilog=(
            "The dataset is a CSV or JSON file with columns source_id, label, category "
            "and optionally score, path and split. All variants of a document or subject "
            "must share source_id, because the split is made per source and checked for overlap. "
            "Without scores no metric is measured; the harness never invents numbers."
        ),
    )
    parser.add_argument(
        "--data",
        required=True,
        type=Path,
        help="CSV or JSON dataset with source_id, label, category (and optional score, path, split).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=REPORTS_DIR,
        help=f"directory for the JSON and CSV reports (default: {REPORTS_DIR}).",
    )
    parser.add_argument(
        "--seen-categories",
        nargs="*",
        default=[],
        metavar="CATEGORY",
        help="manipulation categories the model was trained on; all others are reported as unseen.",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=0.5,
        help="decision threshold applied to the score (default: 0.5).",
    )
    parser.add_argument(
        "--scorer",
        choices=list(scorers.available_scorers()),
        default="precomputed",
        help=(
            "score source: precomputed dataset score column (default) or an optional "
            "model scorer such as deepfake, which reads each record's image path."
        ),
    )
    return parser


def run(model: str, description: str, argv: list[str] | None = None) -> int:
    parser = build_parser(model, description)
    args = parser.parse_args(argv)
    if not 0.0 <= args.threshold <= 1.0:
        parser.error("--threshold must be in [0, 1]")

    try:
        dataset = load_dataset(args.data)
        scorer = scorers.get_scorer(args.scorer)
        scorer.prepare()
        raw_args = sys.argv[1:] if argv is None else argv
        command = " ".join([sys.executable, "-m", f"evaluation.evaluate_{model}", *raw_args])
        report = build_report(
            model,
            dataset,
            command,
            args.seen_categories,
            args.threshold,
            scorer=scorer,
        )
        json_path, csv_path = write_reports(report, args.out)
    except scorers.ScorerUnavailable as error:
        print(f"error: {error}", file=sys.stderr)
        return 3
    except (FileNotFoundError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    overall = report["subsets"]["overall"]
    print(f"{model} evaluation on {dataset.path} ({dataset.sha256[:12]}...)")
    scorer_meta = report.get("scorer") or {}
    scorer_label = scorer_meta.get("name") or "unknown"
    if scorer_meta.get("model"):
        scorer_label += f" ({scorer_meta['model']})"
    print(f"scorer: {scorer_label}")
    if report["unscored"]["items"]:
        print(f"unscored items: {report['unscored']['items']} (excluded from metrics)")
    print(f"split by source_id: {report['split']['sources']}")
    if overall["metrics"] is None:
        print(overall.get("note", "no metrics"))
    else:
        metrics = overall["metrics"]
        print(
            f"accuracy={metrics['accuracy']:.4f} precision={metrics['precision']:.4f} "
            f"recall={metrics['recall']:.4f} f1={metrics['f1']:.4f} "
            f"roc_auc={metrics['roc_auc']}"
        )
    print(f"wrote {json_path}")
    print(f"wrote {csv_path}")
    return 0
