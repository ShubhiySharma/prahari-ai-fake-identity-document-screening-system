"""Optional API-key protection for protected routes.

``API_KEY`` enables the check. When it is unset or blank the local demo
behaviour is unchanged. Comparisons are constant-time and the key is never
logged or returned.
"""

from __future__ import annotations

import hmac
import logging

from fastapi import Depends, HTTPException
from fastapi.security import APIKeyHeader

from backend.core import config

logger = logging.getLogger(__name__)

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)

INVALID_KEY_MESSAGE = "Invalid or missing API key."


def require_api_key(x_api_key: str | None = Depends(api_key_header)) -> None:
    expected = config.API_KEY
    if expected is None:
        return
    if x_api_key is None:
        raise HTTPException(status_code=401, detail=INVALID_KEY_MESSAGE)
    if not hmac.compare_digest(x_api_key.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=401, detail=INVALID_KEY_MESSAGE)
