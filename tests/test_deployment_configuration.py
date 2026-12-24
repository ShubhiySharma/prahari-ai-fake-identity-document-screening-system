"""Deployment configuration and production safety checks."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.core import config
from backend.core.config import parse_cors_origins
from backend.main import app

ROOT = Path(__file__).resolve().parents[1]


def test_cors_origins_defaults_are_local_only():
    assert parse_cors_origins(None) == ["http://127.0.0.1:8000", "http://localhost:8000"]
    assert parse_cors_origins("") == ["http://127.0.0.1:8000", "http://localhost:8000"]
    assert parse_cors_origins("   ") == ["http://127.0.0.1:8000", "http://localhost:8000"]


def test_cors_origins_parse_and_validate():
    origins = parse_cors_origins(
        "https://prahari.pages.dev, https://custom.example.org/"
    )
    assert origins == ["https://prahari.pages.dev", "https://custom.example.org"]

    assert parse_cors_origins("*") == ["*"]
    with pytest.raises(ValueError):
        parse_cors_origins("https://a.example,https://b.example, *")
    with pytest.raises(ValueError):
        parse_cors_origins("https://example.org/api")
    with pytest.raises(ValueError):
        parse_cors_origins("https://example.org?x=1")
    with pytest.raises(ValueError):
        parse_cors_origins("ftp://example.org")


def test_data_dir_moves_runtime_paths_in_subprocess(tmp_path):
    data_dir = tmp_path / "persistent-data"
    audit_db = data_dir / "nested" / "audit.sqlite"
    env = os.environ.copy()
    env["DATA_DIR"] = str(data_dir)
    env["AUDIT_DB_PATH"] = "nested/audit.sqlite"
    code = (
        "from backend.core import config; "
        "print(config.DATA_DIR, config.UPLOADS, config.RESULTS, config.AUDIT_DB_PATH, sep='\\n')"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=True,
    )
    lines = result.stdout.strip().splitlines()
    assert lines[0] == str(data_dir)
    assert lines[1] == str(data_dir / "uploads")
    assert lines[2] == str(data_dir / "results")
    assert lines[3] == str(audit_db)


def test_default_cors_policy_is_restrictive():
    client = TestClient(app)
    allowed = client.options(
        "/api/health",
        headers={
            "Origin": "http://localhost:8000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "X-API-Key",
        },
    )
    assert allowed.status_code in (200, 204)
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:8000"
    assert "x-api-key" in allowed.headers.get("access-control-allow-headers", "").lower()

    blocked = client.options(
        "/api/health",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert blocked.headers.get("access-control-allow-origin") != "https://evil.example"


def test_render_blueprint_describes_free_backend_and_secrets():
    text = (ROOT / "render.yaml").read_text(encoding="utf-8")
    assert "runtime: python" in text
    assert "plan: free" in text
    assert "startCommand: uvicorn backend.main:app --host 0.0.0.0 --port $PORT" in text
    assert "healthCheckPath: /api/health" in text
    assert "API_KEY" in text
    assert "CORS_ORIGINS" in text
    assert "sync: false" in text


def test_cloudflare_pages_function_proxies_api_and_hides_keys():
    text = (ROOT / "functions" / "api" / "[[path]].js").read_text(encoding="utf-8")
    assert "PRAHARI_BACKEND_URL" in text
    assert "PRAHARI_API_KEY" in text
    assert "X-API-Key" in text
    assert "502" in text
    assert "PRAHARI_API_KEY" in text
    assert "secret-key" not in text


def test_vercel_proxy_serves_frontend_and_proxies_api():
    import json

    config = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
    assert config["outputDirectory"] == "frontend"
    assert "build_frontend_config.mjs" in config["buildCommand"]
    routes = config["routes"]
    api_route = next(route for route in routes if route.get("src") == "/api/(.*)")
    assert api_route["dest"] == "/api/proxy"
    transform = api_route["transforms"][0]
    assert transform["type"] == "request.path"
    assert transform["args"] == "/api/$1"
    assert any(route.get("handle") == "filesystem" for route in routes)

    proxy = (ROOT / "api" / "proxy.mjs").read_text(encoding="utf-8")
    assert "PRAHARI_BACKEND_URL" in proxy
    assert "PRAHARI_API_KEY" in proxy
    assert "X-API-Key" in proxy
    assert "503" in proxy
    assert "502" in proxy
    assert "secret-key" not in proxy


def test_index_loads_runtime_config_before_app():
    text = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert '/js/config.js' in text
    assert text.index('/js/config.js') < text.index('/js/helpers.js')
    assert text.index('/js/helpers.js') < text.index('/js/app.js')


def test_frontend_config_is_safe_default():
    text = (ROOT / "frontend" / "js" / "config.js").read_text(encoding="utf-8")
    assert "window.PRAHARI_API_BASE" in text
    assert "PRAHARI_API_KEY" not in text
