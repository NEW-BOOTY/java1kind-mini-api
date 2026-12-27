Copyright © Devin B. Royal. All Rights Reserved.

# Media Transcoding API

Media assets and transcoding jobs with a processing status flow.

Domain: media · Spec hash: `ef55f892721e368302971604738a0e2a07b539979250dba8b49bf83e7c19202a` · Generator: api-factory-v2/0.1.0

## Resources
- `media_assets` — fields: title, source_uri, duration_seconds
- `transcode_jobs` — fields: asset_id, target_format, status

## Run (no Docker required)

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
API_KEY=your-key APP_DB_PATH=./data.db .venv/bin/uvicorn app.main:app --port 8000
```

All `/api/v1/*` endpoints require the `X-API-Key` header. Data persists in SQLite.
Deleting a row that is still referenced by another resource returns 409.

## Test

```bash
.venv/bin/pytest tests/ -q
```

Copyright © 2026 Devin B. Royal. All Rights Reserved.

## OpenAPI

This API is a FastAPI application; its OpenAPI document is served at `/openapi.json` and the compliance summary at `/compliance`.
