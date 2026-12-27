Copyright © Devin B. Royal. All Rights Reserved.

# Cipher Key Registry API

Registry of cryptographic keys with lifecycle status transitions and rotation events.

Domain: credentials · Spec hash: `df05b975547272af45cf866b121c72df4251f3d14786c3ad8a45ce1a9d6e2953` · Generator: api-factory-v2/0.1.0

## Resources
- `key_records` — fields: name, algorithm, status, expires_on
- `rotation_events` — fields: key_id, rotated_on, reason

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
