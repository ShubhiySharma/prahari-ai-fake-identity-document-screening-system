from pathlib import Path
import importlib.util
import logging
import os

ROOT = Path(__file__).resolve().parents[2]
UPLOADS = ROOT / "uploads"
RESULTS = ROOT / "results"
FRONTEND = ROOT / "frontend"
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_MB", "10")) * 1024 * 1024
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
