Copyright © Devin B. Royal. All Rights Reserved.

# Credential Verification API

Issued credentials and third-party verification checks.

Domain: credentials · Spec hash: `d35fe2229613ded7f92d825a3d0f7af41c455e1bfa175270ece0df26f8e4c76d` · Generator: api-factory-v2/0.1.0

## Resources
- `credentials` — fields: credential_id, holder, kind, issued_on, expires_on
- `verifications` — fields: credential_id, verifier, result, checked_at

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
