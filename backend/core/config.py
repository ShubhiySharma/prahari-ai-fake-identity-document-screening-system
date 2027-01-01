from pathlib import Path
from urllib.parse import urlsplit
import importlib.util
import logging
import os

ROOT = Path(__file__).resolve().parents[2]
# Runtime data can be moved to a persistent volume in production.
DATA_DIR = Path(os.getenv("DATA_DIR", str(ROOT)))
UPLOADS = DATA_DIR / "uploads"
RESULTS = DATA_DIR / "results"
JOBS = DATA_DIR / "jobs"
FRONTEND = ROOT / "frontend"
DEFAULT_MAX_UPLOAD_MB = 10
MAX_UPLOAD_MB_LIMIT = 100


def parse_max_upload_mb(value: str | None) -> int:
    """Parse MAX_UPLOAD_MB as a whole number of megabytes, 1 to 100.

    Unset keeps the default. Anything else that is not a whole number in
    range, including a blank value, fails startup so a typo cannot silently
    block every upload or remove the size limit.
    """
    if value is None:
        return DEFAULT_MAX_UPLOAD_MB
    message = (
        f"MAX_UPLOAD_MB must be a whole number from 1 to {MAX_UPLOAD_MB_LIMIT}, "
        f"got {value!r}"
    )
    try:
        parsed = int(value.strip())
    except ValueError:
        raise ValueError(message) from None
    if not 1 <= parsed <= MAX_UPLOAD_MB_LIMIT:
        raise ValueError(message)
    return parsed


MAX_UPLOAD_BYTES = parse_max_upload_mb(os.getenv("MAX_UPLOAD_MB")) * 1024 * 1024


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


def parse_cors_origins(value: str | None) -> list[str]:
    """Parse comma-separated CORS origins.

    Local defaults are same-origin FastAPI hosts. Production deployments should
    set CORS_ORIGINS to the exact browser origin(s), for example a Cloudflare
    Pages URL. A wildcard is accepted only on its own for local experimentation.
    """
    if value is None or not value.strip():
        return ["http://127.0.0.1:8000", "http://localhost:8000"]
    origins = [item.strip().rstrip("/") for item in value.split(",") if item.strip()]
    if not origins:
        return ["http://127.0.0.1:8000", "http://localhost:8000"]
    if "*" in origins and len(origins) > 1:
        raise ValueError("CORS_ORIGINS cannot combine * with explicit origins")
    cleaned: list[str] = []
    for origin in origins:
        if origin == "*":
            cleaned.append(origin)
            continue
        parsed = urlsplit(origin)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "CORS_ORIGINS entries must be http(s) origins without paths or queries"
            )
        normalised = f"{parsed.scheme}://{parsed.netloc}"
        if normalised not in cleaned:
            cleaned.append(normalised)
    return cleaned


CORS_ORIGINS = parse_cors_origins(os.getenv("CORS_ORIGINS"))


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

    find_spec only checks that a package exists; importing OCR or face
    packages (let alone building a reader) is exactly the heavy work a
    health check should not trigger. The OpenCV YuNet + SFace face models
    are downloaded lazily on first use, so availability reports the engine
    capability, not whether the cache files already exist.
    """
    rapid_spec = importlib.util.find_spec("rapidocr_onnxruntime")
    easy_spec = importlib.util.find_spec("easyocr")
    ocr = rapid_spec is not None or easy_spec is not None
    face_model = importlib.util.find_spec("insightface") is not None
    if not face_model:
        try:
            import cv2

            face_model = hasattr(cv2, "FaceDetectorYN") and hasattr(cv2, "FaceRecognizerSF")
        except Exception:
            face_model = False
    return {"ocr": ocr, "face_model": face_model}
# Lightweight OpenCV face models (YuNet + SFace) for consented 1:1 comparison.
# Model files are downloaded lazily into FACE_MODEL_DIR and are not committed.
FACE_MODEL_DIR = os.getenv("FACE_MODEL_DIR", str(ROOT / "models" / "face"))
FACE_MODEL_DOWNLOAD = os.getenv("FACE_MODEL_DOWNLOAD", "true").strip().lower() not in {
    "false",
    "0",
    "no",
    "off",
}
FACE_MATCH_COSINE_THRESHOLD = parse_score_threshold(
    "FACE_MATCH_COSINE_THRESHOLD", os.getenv("FACE_MATCH_COSINE_THRESHOLD"), 0.50
)
DEEPFAKE_MODEL_ID = os.getenv("DEEPFAKE_MODEL_ID", "dima806/deepfake_vs_real_image_detection")
HF_HOME = os.getenv("HF_HOME", str(ROOT / ".hf-cache"))
# Non-sensitive screening metadata index. Created lazily by audit_store.
# Relative AUDIT_DB_PATH values stay inside DATA_DIR so a persistent volume
# keeps uploads, results and history metadata together.
_audit_db_env = os.getenv("AUDIT_DB_PATH")
if _audit_db_env and _audit_db_env.strip():
    _audit_db_path = Path(_audit_db_env.strip())
    AUDIT_DB_PATH = (
        _audit_db_path if _audit_db_path.is_absolute() else DATA_DIR / _audit_db_path
    )
else:
    AUDIT_DB_PATH = RESULTS / "audit.sqlite"
for directory in (UPLOADS, RESULTS, JOBS, AUDIT_DB_PATH.parent):
    directory.mkdir(parents=True, exist_ok=True)

ANALYSIS_MAX_WORKERS = int(os.getenv("ANALYSIS_MAX_WORKERS", "2"))
if ANALYSIS_MAX_WORKERS < 1:
    raise ValueError("ANALYSIS_MAX_WORKERS must be positive")
