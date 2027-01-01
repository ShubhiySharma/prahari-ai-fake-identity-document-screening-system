"""Dashboard request handling (issue #12) and helper wiring (issue #47).

Pure helper behavior is executed by `node --test frontend/tests/helpers.test.mjs`.
These source checks pin the integration behaviors that live in app.js:
timeout/abort wiring, pre-upload validation calls, no alert(), submit
locking, and the script loading order.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_JS = (ROOT / "frontend/js/app.js").read_text(encoding="utf-8")
HELPERS_JS = (ROOT / "frontend/js/helpers.js").read_text(encoding="utf-8")
INDEX = (ROOT / "frontend/index.html").read_text(encoding="utf-8")
CSS = (ROOT / "frontend/css/style.css").read_text(encoding="utf-8")


def test_no_alert_calls_remain():
    assert "alert(" not in APP_JS


def test_request_has_timeout_and_abort_signal():
    assert "new AbortController()" in APP_JS
    assert "signal: activeController.signal" in APP_JS
    assert "REQUEST_TIMEOUT_MS" in APP_JS
    assert "requestTimedOut" in APP_JS
    assert "timed out" in APP_JS


def test_cancel_control_exists_and_aborts():
    assert 'id="cancel-btn"' in INDEX
    assert "userCancelled = true" in APP_JS
    assert "activeController.abort()" in APP_JS


def test_files_validated_before_upload():
    assert "validateFile = (file, label)" in HELPERS_JS
    for mime in ("image/png", "image/jpeg", "image/webp"):
        assert mime in HELPERS_JS
    assert "validateFile(docFile, 'Identity document')" in APP_JS
    assert "validateFile(selfieFile, 'Reference face')" in APP_JS


def test_upload_limit_comes_from_health():
    health_flow = APP_JS.split("const checkHealth = async", 1)[1].split("beforeunload", 1)[0]
    assert "applyUploadLimit(data.max_upload_bytes)" in health_flow
    assert "setMaxUploadBytes(maxUploadBytes)" in APP_JS
    assert 'id="upload-limit"' in INDEX
    assert "querySelector('#upload-limit')" in APP_JS


def test_each_status_code_has_its_own_message():
    for status in (401, 413, 415, 422, 500, 503):
        assert f"{status}:" in HELPERS_JS


def test_non_json_error_body_is_handled():
    assert "response.text()" in APP_JS
    assert "JSON.parse(raw)" in APP_JS


def test_submit_cannot_double_fire_and_is_restored():
    assert "if (requestInFlight) return" in APP_JS
    assert "analyzeBtn.disabled = true" in APP_JS
    # Restored in finally, so errors/timeouts/cancel all re-enable it.
    finally_block = APP_JS.split("} finally {", 1)[1]
    assert "analyzeBtn.disabled = false" in finally_block
    assert "loading.hidden = true" in finally_block


def test_screening_uses_async_job_flow_and_recovery():
    assert "/api/screening/jobs" in APP_JS
    assert "Idempotency-Key" in APP_JS
    assert "/result" in APP_JS
    assert "/cancel" in APP_JS
    assert "jobStageStates" in APP_JS
    assert "pollDelayMs" in APP_JS
    assert "localStorage" in APP_JS
    assert "retry-screening-btn" in APP_JS
    assert "retryPollBtn" in APP_JS
    assert 'id="retry-poll-btn"' in INDEX
    assert "data-state" in APP_JS


def test_inline_message_area_exists_with_styles():
    assert 'id="form-message"' in INDEX
    assert 'role="alert"' in INDEX
    assert ".form-message" in CSS
    assert ".primary-btn:disabled" in CSS


def test_helpers_script_loads_before_app():
    assert 'src="/js/helpers.js"' in INDEX
    assert 'src="/js/app.js"' in INDEX
    assert INDEX.index('src="/js/helpers.js"') < INDEX.index('src="/js/app.js"')
    assert "window.PrahariHelpers" in APP_JS


def test_header_has_separate_mode_and_engine_pills():
    assert 'id="mode-pill"' in INDEX
    assert 'id="mode-text"' in INDEX
    assert 'id="engine-pill"' in INDEX
    assert 'id="engine-text"' in INDEX
    assert "Checking mode…" in INDEX
    assert "Checking engines…" in INDEX
    assert "System Ready" not in INDEX
    assert "AI Engine Active" not in INDEX


def test_dashboard_health_request_is_short_timeout_and_cancellable():
    assert "HEALTH_REQUEST_TIMEOUT_MS" in APP_JS
    assert "signal: controller.signal" in APP_JS
    assert "controller.abort()" in APP_JS
    assert "beforeunload" in APP_JS
    assert "deriveHealthStatus" in APP_JS
    assert "setHealthStatus" in APP_JS
