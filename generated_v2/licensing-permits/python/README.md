Copyright © Devin B. Royal. All Rights Reserved.

# Licensing Permits API

Permits with a review lifecycle and inspection records.

Domain: licensing · Spec hash: `66c78b4d2a4e61b53b93cb7bdba6b6ab8b231387b6e9e203a16db0899ec839ec` · Generator: api-factory-v2/0.1.0

## Resources
- `permits` — fields: permit_number, applicant, kind, status
- `inspections` — fields: permit_id, inspector, passed, inspected_on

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
