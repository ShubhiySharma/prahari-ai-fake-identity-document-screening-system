from pathlib import Path
import importlib.util
import logging
import os

ROOT = Path(__file__).resolve().parents[2]
UPLOADS = ROOT / "uploads"
RESULTS = ROOT / "results"
FRONTEND = ROOT / "frontend"
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_MB", "10")) * 1024 * 1024


def parse_positive_int(name: str, value: str | None, default: int) -> int:
    """Parse a positive integer setting, failing loudly on bad values."""
    if value is None or not value.strip():
        return default
    try:
        parsed = int(value.strip())
    except ValueError:
        raise ValueError(f"{name} must be a positive integer, got {value!r}") from None
    if parsed <= 0:
        raise ValueError(f"{name} must be a positive integer, got {value!r}")
    return parsed


# Decoded image bounds checked before full processing. Defaults allow
# ordinary phone photos while rejecting decompression bombs.
MAX_IMAGE_PIXELS = parse_positive_int("MAX_IMAGE_PIXELS", os.getenv("MAX_IMAGE_PIXELS"), 25_000_000)
MAX_IMAGE_DIMENSION = parse_positive_int("MAX_IMAGE_DIMENSION", os.getenv("MAX_IMAGE_DIMENSION"), 10_000)
_TRUE_VALUES = {"true", "1", "yes", "on"}
_FALSE_VALUES = {"false", "0", "no", "off"}


def parse_demo_mode(value: str | None) -> bool:
    """Parse DEMO_MODE strictly.

    A typo must fail loudly at startup instead of silently flipping (or
    not flipping) the mode the API reports. Unset/blank keeps the safe
    default: demo mode on, so results are never labelled as model
    output unless someone opted in on purpose.
    """
    if value is None or not value.strip():
        return True
    normalised = value.strip().lower()
    if normalised in _TRUE_VALUES:
        return True
    if normalised in _FALSE_VALUES:
        return False
    raise ValueError(
        f"DEMO_MODE must be one of {sorted(_TRUE_VALUES | _FALSE_VALUES)}, "
        f"got {value!r}"
    )


DEMO_MODE = parse_demo_mode(os.getenv("DEMO_MODE"))


def parse_api_key(value: str | None) -> str | None:
    """Return the configured API key, or None when unset or blank.

    The value is never logged. A short key is accepted with a warning
    because local deployments may use simple values, but operators are
    told to use a longer secret.
    """
    if value is None:
        return None
    key = value.strip()
    return key or None


API_KEY = parse_api_key(os.getenv("API_KEY"))
if API_KEY is not None and len(API_KEY) < 16:
    logging.getLogger(__name__).warning(
        "API_KEY is shorter than 16 characters; use a longer secret for deployment."
    )


def parse_score_threshold(name: str, value: str | None, default: float) -> float:
    """Parse a score threshold in [0, 1], failing loudly on bad values."""
    if value is None or not value.strip():
        return default
    try:
        parsed = float(value.strip())
    except ValueError:
        raise ValueError(f"{name} must be a number between 0 and 1, got {value!r}") from None
    if not 0.0 <= parsed <= 1.0:
        raise ValueError(f"{name} must be a number between 0 and 1, got {value!r}")
    return parsed


def parse_non_negative_int(name: str, value: str | None, default: int) -> int:
    """Parse a non-negative integer setting, failing loudly on bad values."""
    if value is None or not value.strip():
        return default
    try:
        parsed = int(value.strip())
    except ValueError:
        raise ValueError(f"{name} must be a non-negative integer, got {value!r}") from None
    if parsed < 0:
        raise ValueError(f"{name} must be a non-negative integer, got {value!r}")
    return parsed


# Identity face-quality thresholds. Default 0 disables each gate so existing
# behaviour stays unchanged until calibrated defaults are approved.
IDENTITY_MIN_DETECTION_SCORE = parse_score_threshold(
    "IDENTITY_MIN_DETECTION_SCORE", os.getenv("IDENTITY_MIN_DETECTION_SCORE"), 0.0
)
IDENTITY_MIN_FACE_SIZE_PX = parse_non_negative_int(
    "IDENTITY_MIN_FACE_SIZE_PX", os.getenv("IDENTITY_MIN_FACE_SIZE_PX"), 0
)


def runtime_mode(demo_mode: bool | None = None) -> str:
    """The single place the reported mode string comes from."""
    if demo_mode is None:
        demo_mode = DEMO_MODE
    return "DEMO" if demo_mode else "AI MODEL"


def engine_availability() -> dict[str, bool]:
    """Which optional engines are installed, without loading any model.

    find_spec only checks that the package exists; importing easyocr /
    insightface (let alone building a reader) is exactly the heavy work
    a health check should not trigger.
    """
    return {
        "ocr": importlib.util.find_spec("easyocr") is not None,
        "face_model": importlib.util.find_spec("insightface") is not None,
    }
DEEPFAKE_MODEL_ID = os.getenv("DEEPFAKE_MODEL_ID", "dima806/deepfake_vs_real_image_detection")
HF_HOME = os.getenv("HF_HOME", str(ROOT / ".hf-cache"))
# Non-sensitive screening metadata index. Created lazily by audit_store.
AUDIT_DB_PATH = Path(os.getenv("AUDIT_DB_PATH", str(RESULTS / "audit.sqlite")))
for directory in (UPLOADS, RESULTS):
    directory.mkdir(parents=True, exist_ok=True)

ANALYSIS_MAX_WORKERS = int(os.getenv("ANALYSIS_MAX_WORKERS", "2"))
if ANALYSIS_MAX_WORKERS < 1:
    raise ValueError("ANALYSIS_MAX_WORKERS must be positive")
