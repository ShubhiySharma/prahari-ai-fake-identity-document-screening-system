"""Pluggable scorers for optional model-backed evaluation.

The default harness path uses precomputed scores from the dataset. A scorer
can also run an optional model over each record's image path. Model imports
stay lazy so the default path and clean-clone tests never need the optional
AI packages, model files or network access.

Adding a new scorer means implementing ``name``, ``provenance()``,
``prepare()`` and ``score(record, base_dir)`` and adding an entry to
``_SCORERS``. ``record`` only needs ``source_id``, ``label``, ``category``,
``score`` and ``path`` attributes. ``score`` returns a ``ScorerResult`` with
either a probability for the manipulated class or an explicit reason why no
score was produced. Never return a fabricated score.
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol

OPTIONAL_DEEPFAKE_PACKAGES = ("torch", "transformers", "insightface")


class ScorerUnavailable(RuntimeError):
    """Raised when a scorer cannot load at all."""


@dataclass
class ScorerResult:
    score: float | None = None
    reason: str | None = None


class Scorer(Protocol):
    name: str

    def provenance(self) -> dict[str, Any]:
        ...

    def prepare(self) -> None:
        ...

    def score(self, record: Any, base_dir: Path) -> ScorerResult:
        ...


class PrecomputedScorer:
    """Use the dataset score column as-is. Missing scores stay unscored."""

    name = "precomputed"

    def provenance(self) -> dict[str, Any]:
        return {"name": self.name, "model": None}

    def prepare(self) -> None:
        return None

    def score(self, record: Any, base_dir: Path) -> ScorerResult:
        if getattr(record, "score", None) is None:
            return ScorerResult(None, "no precomputed score in dataset")
        return ScorerResult(float(record.score), None)


class DeepfakeScorer:
    """Run the repository deepfake adapter over each record's image path.

    The positive class is the adapter's ``manipulation_probability_estimate``
    for the manipulated/synthetic class, matching the harness score column.
    """

    name = "deepfake"

    def __init__(
        self,
        adapter: Callable[[Any], dict[str, Any]] | None = None,
        model_id: str | None = None,
    ) -> None:
        self._adapter = adapter
        self._model_id = model_id
        self._observed_model: str | None = None

    def _resolved_model_id(self) -> str | None:
        if self._model_id is not None:
            return self._model_id
        from backend.core import config

        return config.DEEPFAKE_MODEL_ID

    def provenance(self) -> dict[str, Any]:
        model = self._observed_model or self._resolved_model_id()
        return {"name": self.name, "model": model}

    def prepare(self) -> None:
        if self._adapter is not None:
            return
        missing = [
            package
            for package in OPTIONAL_DEEPFAKE_PACKAGES
            if importlib.util.find_spec(package) is None
        ]
        if missing:
            raise ScorerUnavailable(
                "The deepfake scorer needs the optional AI packages from "
                f"requirements-ai.txt (missing: {', '.join(missing)}). Install them "
                "and configure DEEPFAKE_MODEL_ID, or use --scorer precomputed."
            )
        model_id = self._resolved_model_id()
        if not model_id:
            raise ScorerUnavailable(
                "DEEPFAKE_MODEL_ID is not configured. Set it to a local or "
                "Hugging Face checkpoint, or use --scorer precomputed."
            )
        self._model_id = model_id

    def score(self, record: Any, base_dir: Path) -> ScorerResult:
        raw_path = getattr(record, "path", None)
        if not raw_path:
            return ScorerResult(None, "missing image path")
        path = Path(raw_path)
        if not path.is_absolute():
            path = Path(base_dir) / path
        if not path.is_file():
            return ScorerResult(None, "image file not found")
        try:
            import cv2
        except ImportError:
            raise ScorerUnavailable(
                "OpenCV is required to read images for the deepfake scorer; "
                "install requirements.txt or use --scorer precomputed."
            ) from None
        image = cv2.imread(str(path))
        if image is None:
            return ScorerResult(None, "unreadable image")

        adapter = self._adapter
        if adapter is None:
            from backend.services.deepfake_service import analyze_deepfake as adapter
        try:
            result = adapter(image)
        except Exception:
            return ScorerResult(None, "deepfake model failed to run")

        if not isinstance(result, dict):
            return ScorerResult(None, "deepfake adapter returned no result")
        model = result.get("model")
        if isinstance(model, str) and model:
            self._observed_model = model

        status = str(result.get("status") or "").upper()
        if status == "SUCCESS":
            probability = result.get("manipulation_probability_estimate")
            try:
                score = float(probability)
            except (TypeError, ValueError):
                return ScorerResult(None, "deepfake adapter returned no probability")
            if not 0.0 <= score <= 1.0:
                return ScorerResult(None, "deepfake probability outside [0, 1]")
            return ScorerResult(score, None)

        reasons = {
            "NO_FACE_DETECTED": "no face detected",
            "INVALID_IMAGE": "unreadable image",
            "MODEL_UNAVAILABLE": "deepfake model unavailable",
            "FACE_DETECTOR_ERROR": "face detector unavailable",
        }
        reason = reasons.get(status) or (
            f"deepfake scorer did not return a score ({status or 'unknown status'})"
        )
        error_code = result.get("error_code")
        if error_code:
            reason = f"{reason} [{error_code}]"
        return ScorerResult(None, reason)


_SCORERS: dict[str, Callable[..., Scorer]] = {
    PrecomputedScorer.name: PrecomputedScorer,
    DeepfakeScorer.name: DeepfakeScorer,
}


def available_scorers() -> tuple[str, ...]:
    return tuple(_SCORERS)


def get_scorer(name: str) -> Scorer:
    try:
        factory = _SCORERS[name]
    except KeyError:
        raise ValueError(
            f"unknown scorer {name!r}; available: {', '.join(available_scorers())}"
        ) from None
    return factory()
