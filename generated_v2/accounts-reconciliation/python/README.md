Copyright © Devin B. Royal. All Rights Reserved.

# Accounts Reconciliation API

Ledger accounts whose balance is the computed sum of journal entries.

Domain: accounts · Spec hash: `44e552edf2adb66c1d904e4e4306ce89cfca9efa096e0265f1eb8033ab222d84` · Generator: api-factory-v2/0.1.0

## Resources
- `accounts` — fields: account_number, name, currency, balance_cents
- `journal_entries` — fields: account_id, amount_cents, memo, posted_on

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
