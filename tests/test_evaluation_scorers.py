"""Optional model-backed scoring for the evaluation harness (issue #45)."""

from __future__ import annotations

import csv
import json
import sys
import types
from pathlib import Path

import pytest
from PIL import Image

from evaluation import evaluate_deepfake
from evaluation import harness
from evaluation import scorers
from evaluation.harness import Record, build_report, load_dataset


def _make_png(path: Path) -> Path:
    Image.new("RGB", (16, 16), (180, 120, 90)).save(path, format="PNG")
    return path


def _record(source_id="s1", label=1, category="face_swap", score=None, path=None):
    return Record(
        source_id=source_id,
        label=label,
        category=category,
        score=score,
        path=path,
    )


def _fake_data(tmp_path, rows):
    data = tmp_path / "data.csv"
    lines = ["source_id,label,category,path"]
    lines.extend(rows)
    data.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return data


def test_scorer_selection_and_invalid_name():
    assert "precomputed" in scorers.available_scorers()
    assert "deepfake" in scorers.available_scorers()
    assert isinstance(scorers.get_scorer("precomputed"), scorers.PrecomputedScorer)
    assert isinstance(scorers.get_scorer("deepfake"), scorers.DeepfakeScorer)
    with pytest.raises(ValueError, match="unknown scorer"):
        scorers.get_scorer("nope")


def test_precomputed_scorer_semantics(tmp_path):
    scorer = scorers.PrecomputedScorer()
    assert scorer.prepare() is None
    assert scorer.provenance()["name"] == "precomputed"
    scored = scorer.score(_record(score=0.4), tmp_path)
    assert scored.score == 0.4
    assert scored.reason is None
    missing = scorer.score(_record(score=None), tmp_path)
    assert missing.score is None
    assert "no precomputed score" in missing.reason


def test_deepfake_scorer_success_uses_adapter_probability(tmp_path):
    image_path = _make_png(tmp_path / "face.png")
    calls = []

    def adapter(image):
        calls.append(image.shape)
        return {
            "status": "SUCCESS",
            "manipulation_probability_estimate": 0.73,
            "model": "fake/model-v1",
        }

    scorer = scorers.DeepfakeScorer(adapter=adapter)
    scorer.prepare()
    outcome = scorer.score(_record(path="face.png"), tmp_path)
    assert outcome.score == pytest.approx(0.73)
    assert outcome.reason is None
    assert calls == [(16, 16, 3)]
    assert scorer.provenance() == {"name": "deepfake", "model": "fake/model-v1"}
    assert image_path.exists()


def test_deepfake_scorer_lazy_default_adapter_is_monkeypatchable(tmp_path, monkeypatch):
    _make_png(tmp_path / "face.png")
    fake_module = types.ModuleType("backend.services.deepfake_service")

    def analyze_deepfake(image):
        return {
            "status": "SUCCESS",
            "manipulation_probability_estimate": 0.91,
            "model": "lazy/model",
        }

    fake_module.analyze_deepfake = analyze_deepfake
    monkeypatch.setitem(sys.modules, "backend.services.deepfake_service", fake_module)
    scorer = scorers.DeepfakeScorer()
    outcome = scorer.score(_record(path="face.png"), tmp_path)
    assert outcome.score == pytest.approx(0.91)
    assert scorer.provenance()["model"] == "lazy/model"


def test_deepfake_scorer_missing_and_unreadable_paths(tmp_path):
    scorer = scorers.DeepfakeScorer(adapter=lambda image: {"status": "SUCCESS"})
    assert scorer.prepare() is None

    no_path = scorer.score(_record(path=None), tmp_path)
    assert no_path.score is None
    assert no_path.reason == "missing image path"

    absent = scorer.score(_record(path="missing.png"), tmp_path)
    assert absent.score is None
    assert absent.reason == "image file not found"

    (tmp_path / "bad.png").write_bytes(b"not an image")
    unreadable = scorer.score(_record(path="bad.png"), tmp_path)
    assert unreadable.score is None
    assert unreadable.reason == "unreadable image"


def test_deepfake_scorer_adapter_failure_is_unscored(tmp_path):
    _make_png(tmp_path / "face.png")

    def broken_adapter(image):
        raise RuntimeError("simulated model load failure")

    outcome = scorers.DeepfakeScorer(adapter=broken_adapter).score(
        _record(path="face.png"), tmp_path
    )
    assert outcome.score is None
    assert outcome.reason == "deepfake model failed to run"


def test_deepfake_scorer_no_face_and_unavailable_are_unscored(tmp_path):
    _make_png(tmp_path / "face.png")

    no_face = scorers.DeepfakeScorer(adapter=lambda image: {"status": "NO_FACE_DETECTED"})
    outcome = no_face.score(_record(path="face.png"), tmp_path)
    assert outcome.score is None
    assert outcome.reason == "no face detected"

    unavailable = scorers.DeepfakeScorer(
        adapter=lambda image: {
            "status": "MODEL_UNAVAILABLE",
            "error_code": "DEEPFAKE_MODEL_UNAVAILABLE",
        }
    )
    outcome = unavailable.score(_record(path="face.png"), tmp_path)
    assert outcome.score is None
    assert "deepfake model unavailable" in outcome.reason
    assert "DEEPFAKE_MODEL_UNAVAILABLE" in outcome.reason

    bad_prob = scorers.DeepfakeScorer(
        adapter=lambda image: {"status": "SUCCESS", "manipulation_probability_estimate": None}
    )
    outcome = bad_prob.score(_record(path="face.png"), tmp_path)
    assert outcome.score is None
    assert "no probability" in outcome.reason

    wrong_range = scorers.DeepfakeScorer(
        adapter=lambda image: {"status": "SUCCESS", "manipulation_probability_estimate": 1.5}
    )
    outcome = wrong_range.score(_record(path="face.png"), tmp_path)
    assert outcome.score is None
    assert "outside" in outcome.reason


def test_deepfake_scorer_prepare_reports_missing_optional_packages(monkeypatch):
    monkeypatch.setattr(scorers.importlib.util, "find_spec", lambda name: None)
    with pytest.raises(scorers.ScorerUnavailable, match="requirements-ai.txt"):
        scorers.DeepfakeScorer().prepare()
    # Injected adapters skip package discovery, so tests work without AI packages.
    scorers.DeepfakeScorer(adapter=lambda image: {}).prepare()


def test_deepfake_scorer_prepare_requires_model_id(monkeypatch):
    monkeypatch.setattr(scorers.importlib.util, "find_spec", lambda name: object())
    with pytest.raises(scorers.ScorerUnavailable, match="DEEPFAKE_MODEL_ID"):
        scorers.DeepfakeScorer(model_id="").prepare()


def test_build_report_with_scorer_tracks_provenance_and_unscored(tmp_path):
    _make_png(tmp_path / "good.png")
    data = _fake_data(
        tmp_path,
        ["good,1,face_swap,good.png", "missing,0,none,missing.png"],
    )
    dataset = load_dataset(data)

    class FakeDeepfake(scorers.DeepfakeScorer):
        def __init__(self):
            super().__init__(adapter=lambda image: {
                "status": "SUCCESS",
                "manipulation_probability_estimate": 0.8,
                "model": "fake/model-v1",
            })

    scorer = FakeDeepfake()
    report = build_report(
        "deepfake",
        dataset,
        "python -m evaluation.evaluate_deepfake --data data.csv --scorer deepfake",
        seen_categories=["face_swap"],
        threshold=0.5,
        scorer=scorer,
    )

    assert report["scorer"] == {"name": "deepfake", "model": "fake/model-v1"}
    assert report["unscored"]["items"] == 1
    assert report["unscored"]["by_reason"] == {"image file not found": 1}
    assert report["unscored"]["records"][0]["source_id"] == "missing"
    overall = report["subsets"]["overall"]
    assert overall["items"] == 2
    assert overall["scored_items"] == 1
    assert overall["unscored_items"] == 1
    # Metrics come only from the scored row (label 1, score 0.8 -> predicted 1).
    assert overall["metrics"]["accuracy"] == 1.0
    assert report["data"]["sha256"] == dataset.sha256
    assert "scorer deepfake" in report["command"]

    json_path, csv_path = harness.write_reports(report, tmp_path / "reports")
    written = json.loads(json_path.read_text(encoding="utf-8"))
    assert written["scorer"]["model"] == "fake/model-v1"
    assert written["unscored"]["items"] == 1
    with csv_path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    overall_row = next(row for row in rows if row["subset"] == "overall")
    assert overall_row["scorer"] == "deepfake"
    assert overall_row["unscored_items"] == "1"
    assert overall_row["scorer_model"] == "fake/model-v1"


def test_precomputed_report_carries_scorer_metadata_and_unscored_counts(tmp_path):
    data = tmp_path / "data.csv"
    data.write_text("source_id,label,category,score\ns1,1,text,0.9\ns2,0,text,\n", encoding="utf-8")
    dataset = load_dataset(data)
    report = build_report("identity", dataset, "cmd", [], 0.5, scorer=scorers.PrecomputedScorer())
    assert report["scorer"]["name"] == "precomputed"
    assert report["unscored"]["items"] == 1
    assert report["unscored"]["by_reason"] == {"no precomputed score in dataset": 1}
    assert report["subsets"]["overall"]["scored_items"] == 1
    assert report["subsets"]["overall"]["unscored_items"] == 1


def test_cli_uses_injected_fake_scorer_and_preserves_metadata(tmp_path, monkeypatch):
    data = _fake_data(tmp_path, ["s1,1,face_swap,", "s2,0,none,"])
    out = tmp_path / "reports"

    class FakeScorer:
        name = "fake"

        def provenance(self):
            return {"name": "fake", "model": "fake-v1"}

        def prepare(self):
            return None

        def score(self, record, base_dir):
            return scorers.ScorerResult(0.9 if record.label == 1 else 0.1, None)

    monkeypatch.setattr(scorers, "get_scorer", lambda name: FakeScorer())
    exit_code = evaluate_deepfake.main(
        ["--data", str(data), "--out", str(out), "--scorer", "deepfake"]
    )
    assert exit_code == 0
    report = json.loads((out / "deepfake_evaluation.json").read_text(encoding="utf-8"))
    assert report["scorer"] == {"name": "fake", "model": "fake-v1"}
    assert report["command"].endswith("--scorer deepfake")
    assert report["subsets"]["overall"]["metrics"]["accuracy"] == 1.0
    assert report["data"]["sha256"] == harness.file_sha256(data)


def test_cli_rejects_invalid_scorer_name(tmp_path):
    data = _fake_data(tmp_path, ["s1,1,face_swap,"])
    with pytest.raises(SystemExit) as error:
        evaluate_deepfake.main(["--data", str(data), "--scorer", "nope"])
    assert error.value.code == 2


def test_cli_reports_unavailable_scorer_with_nonzero_exit(tmp_path, monkeypatch, capsys):
    data = _fake_data(tmp_path, ["s1,1,face_swap,"])
    monkeypatch.setattr(scorers.importlib.util, "find_spec", lambda name: None)
    exit_code = evaluate_deepfake.main(
        ["--data", str(data), "--out", str(tmp_path / "reports"), "--scorer", "deepfake"]
    )
    assert exit_code == 3
    captured = capsys.readouterr()
    assert "requirements-ai.txt" in captured.err
    assert not (tmp_path / "reports" / "deepfake_evaluation.json").exists()


def test_default_cli_precomputed_path_unchanged(tmp_path):
    data = _fake_data(tmp_path, ["s1,1,face_swap,", "s2,0,none,"])
    data.write_text(
        "source_id,label,category,score,path\ns1,1,face_swap,0.9,\ns2,0,none,0.1,\n",
        encoding="utf-8",
    )
    out = tmp_path / "reports"
    exit_code = evaluate_deepfake.main(["--data", str(data), "--out", str(out)])
    assert exit_code == 0
    report = json.loads((out / "deepfake_evaluation.json").read_text(encoding="utf-8"))
    assert report["scorer"]["name"] == "precomputed"
    assert report["unscored"]["items"] == 0
    assert report["subsets"]["overall"]["metrics"]["accuracy"] == 1.0
