Copyright © Devin B. Royal. All Rights Reserved.

# Contract Register API

Contracts with review/signing lifecycle and expiry ordering.

Domain: legal · Spec hash: `d4da34c7251f2908e1e719b601a875b7ab9c7e4309d1c5696b8b9c59c8169f58` · Generator: api-factory-v2/0.1.0

## Resources
- `contracts` — fields: reference, counterparty, value_cents, status, effective_on, expires_on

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
