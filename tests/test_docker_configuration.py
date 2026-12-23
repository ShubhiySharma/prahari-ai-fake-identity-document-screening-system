"""Static configuration checks for the hardened Docker image (issue #48)."""
from fnmatch import fnmatchcase
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")
DOCKERIGNORE = (ROOT / ".dockerignore").read_text(encoding="utf-8")


def _patterns():
    return [
        line.strip().rstrip("/")
        for line in DOCKERIGNORE.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def _is_ignored(path: str) -> bool:
    candidates = []
    parts = path.split("/")
    for index in range(1, len(parts) + 1):
        candidates.append("/".join(parts[:index]))
    return any(
        fnmatchcase(candidate, pattern)
        for pattern in _patterns()
        for candidate in candidates
    )


def test_dockerignore_excludes_secrets_git_envs_caches_and_runtime_data():
    excluded = [
        ".env",
        ".env.local",
        ".git/config",
        ".github/workflows/ci.yml",
        ".venv/bin/python",
        "venv/bin/python",
        "backend/__pycache__/main.cpython-311.pyc",
        "tests/__pycache__/test_api.pyc",
        ".pytest_cache/v/cache/lastfailed",
        ".ruff_cache/0.17.6/data",
        ".hf-cache/model.bin",
        "uploads/identity.png",
        "results/result.json",
        "reports/report.txt",
        "models/checkpoint.pt",
        "datasets/identity/photo.jpg",
        "datasets/identity_v2/photo.jpg",
        "datasets/identity_v2_hf_raw_faces/photo.jpg",
        "datasets/synthetic/photo.jpg",
        "datasets/test_face.jpg",
        "datasets/test_insightface.py",
        "scratch/notes.txt",
        "logs/app.log",
        "server.log",
        "validation_output.log",
    ]
    missing = [path for path in excluded if not _is_ignored(path)]
    assert not missing, f"Paths should be excluded from the Docker context: {missing}"


def test_dockerignore_keeps_runtime_application_files():
    included = [
        "backend/main.py",
        "backend/core/config.py",
        "frontend/index.html",
        "frontend/js/app.js",
        "frontend/css/style.css",
        "datasets/demo/demo_real_01.png",
        "requirements.txt",
    ]
    ignored = [path for path in included if _is_ignored(path)]
    assert not ignored, f"Runtime files must not be excluded: {ignored}"


def test_dockerfile_runs_as_non_root_user_with_owned_runtime_dirs():
    assert re.search(r"^\s*USER\s+prahari\s*$", DOCKERFILE, re.MULTILINE)
    assert "groupadd --gid 10001 prahari" in DOCKERFILE
    assert "useradd --uid 10001 --gid 10001" in DOCKERFILE
    assert "COPY --chown=prahari:prahari . ." in DOCKERFILE
    assert "mkdir -p uploads results reports" in DOCKERFILE
    assert "chown -R prahari:prahari uploads results reports" in DOCKERFILE
    assert "USER root" not in DOCKERFILE


def test_dockerfile_has_stdlib_healthcheck_for_api_health():
    match = re.search(
        r"^\s*HEALTHCHECK\s+(?P<options>[^\n]+)\n\s*CMD\s+(?P<command>.+)$",
        DOCKERFILE,
        re.MULTILINE,
    )
    assert match, "Dockerfile must define a HEALTHCHECK"
    options = match.group("options")
    command = match.group("command")
    assert "--interval=" in options
    assert "--timeout=5s" in options
    assert "--retries=" in options
    assert "urllib.request.urlopen" in command
    assert "http://127.0.0.1:8000/api/health" in command
    assert "timeout=5" in command
    assert "|| exit 1" in command
    python_code = re.search(r'python -c "([^"]+)"', command)
    assert python_code, "Healthcheck must call python -c"
    compile(python_code.group(1), "Dockerfile-healthcheck", "exec")


def test_dockerfile_preserves_port_command_and_default_dependencies():
    assert re.search(r"^\s*EXPOSE\s+8000\s*$", DOCKERFILE, re.MULTILINE)
    assert (
        'CMD ["sh", "-c", "uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000}"]'
        in DOCKERFILE
    )
    assert "pip install --no-cache-dir -r requirements.txt" in DOCKERFILE
    active_lines = [
        line.strip()
        for line in DOCKERFILE.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert not any("requirements-ai.txt" in line for line in active_lines)
