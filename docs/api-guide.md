# API Guide

## Health check

Checks whether the service is running.

**Request**

```powershell
curl.exe http://127.0.0.1:8000/api/health
```

**Response (200)**

```json
{
  "status": "ok",
  "mode": "DEMO",
  "message": "Service is running. Demo results are not trained-model predictions.",
  "engines": {
    "ocr": true,
    "face_model": true
  },
  "max_upload_bytes": 10485760
}
```

`max_upload_bytes` is the upload limit set by `MAX_UPLOAD_MB`.

## Analyze a document

Screens a document image. Fields:

- `document` (file, required)
- `selfie` (file, optional; required for `identity` mode)
- `scan_mode` (`quick`, `full`, `identity`, `integrity`; default `full`)

```powershell
curl.exe -i -X POST http://127.0.0.1:8000/api/analyze -F "document=@datasets/demo/demo_real_01.png" -F "scan_mode=quick"
```

**Response (200, shortened)**

```json
{
  "id": "56d1c5c59c1b41349f569273fe45b1bb",
  "scan_mode": "quick",
  "mode": "DEMO",
  "screening_risk": "LOW",
  "risk_score": 10,
  "verdict": "UNKNOWN",
  "requires_manual_review": false
}
```

## Get a saved result

Use the `id` returned by analyze.

```powershell
curl.exe -i http://127.0.0.1:8000/api/result/56d1c5c59c1b41349f569273fe45b1bb
```

## Single checks

Each takes one image in the `document` field.

```powershell
curl.exe -X POST http://127.0.0.1:8000/api/ocr -F "document=@datasets/demo/demo_real_01.png"
curl.exe -X POST http://127.0.0.1:8000/api/tampering -F "document=@datasets/demo/demo_real_01.png"
curl.exe -X POST http://127.0.0.1:8000/api/deepfake -F "document=@datasets/demo/demo_real_01.png"
```

## Face comparison

Both `document` and `selfie` are required. Use synthetic images only.

```powershell
curl.exe -X POST http://127.0.0.1:8000/api/face-match -F "document=@datasets/demo/demo_real_01.png" -F "selfie=@datasets/demo/demo_real_02.png"
curl.exe -X POST http://127.0.0.1:8000/api/v2/verify-identity -F "document=@datasets/demo/demo_real_01.png" -F "selfie=@datasets/demo/demo_real_02.png"
```

## File routes

Use the paths returned in the `images` object of an analyze response.

```powershell
curl.exe -o original.png http://127.0.0.1:8000/api/upload/<filename>
curl.exe -o heatmap.jpg http://127.0.0.1:8000/api/files/<filename>
```

## HTTP status codes

| Code | Meaning |
|---|---|
| 200 | Success |
| 401 | Conditional: missing or wrong API key |
| 404 | Result or file not found |
| 413 | File is empty or too large |
| 415 | Unsupported file type, or content does not match the type |
| 422 | Missing or invalid input |
| 500 | Server error |

See [error codes](error-codes.md) for details. Interactive docs: http://127.0.0.1:8000/docs
