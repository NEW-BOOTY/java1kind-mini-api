Copyright © Devin B. Royal. All Rights Reserved.

# Security Incidents API

Security incidents with a response lifecycle and analyst notes.

Domain: cybersecurity · Spec hash: `e9d281ec1d9e8af55ce0ea260a389dbe71cb055ce32c1f240ac6c97f641f18d4` · Generator: api-factory-v2/0.1.0

## Resources
- `incidents` — fields: reference, severity, status, detected_at
- `incident_notes` — fields: incident_id, author, body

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
