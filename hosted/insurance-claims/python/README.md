Copyright © Devin B. Royal. All Rights Reserved.

# Insurance Claims API

Policies and claims with a strict adjudication status flow.

Domain: insurance · Spec hash: `386f232c5e050fe00bfe546b97dc81272219f0fc80bcc807a828e7b53c44dc11` · Generator: api-factory-v2/0.1.0

## Resources
- `policies` — fields: policy_number, holder, coverage_cents
- `claims` — fields: policy_id, amount_cents, status, filed_on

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
