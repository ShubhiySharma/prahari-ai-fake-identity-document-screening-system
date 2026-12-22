# API error codes

When a service cannot run, the response carries a stable machine-readable
`error_code` and a fixed, user-facing message in `note` or `warning`.
Unexpected server errors return HTTP 500 with `error_code` and `message`.
Raw exception text, local file paths, stack traces and dependency versions
are never returned; the full exception is written to the server log instead.
Existing keys such as `status`, `prediction`, `note` and `warning` are kept.

| Code | Where | Meaning |
| --- | --- | --- |
| `OCR_ENGINE_UNAVAILABLE` | OCR result (`/api/ocr`, `/api/analyze`) | The OCR engine could not process the image. |
| `FACE_DETECTOR_UNAVAILABLE` | Deepfake result | Face detection failed or is not installed. |
| `DEEPFAKE_MODEL_UNAVAILABLE` | Deepfake result | The deepfake checkpoint could not be loaded or executed. |
| `IDENTITY_MODEL_UNAVAILABLE` | Identity verification result | The verification model could not be loaded. |
| `FORENSICS_MODEL_UNAVAILABLE` | Forensics face result | The deepfake checkpoint could not be loaded or executed. |
| `INTERNAL_ERROR` | Any endpoint (HTTP 500) | Unexpected server error; details are only in the server log. |

Clients should branch on `error_code`, not on the message text.

## Authentication errors

When `API_KEY` is configured, a protected `/api/*` route returns HTTP 401
with the fixed message `Invalid or missing API key.` when the `X-API-Key`
header is missing or wrong. The response never includes the configured key.
