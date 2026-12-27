Copyright © Devin B. Royal. All Rights Reserved.

# Loyalty Points Ledger API

Members earn and redeem loyalty points; the balance is the sum of ledger transactions and can never go negative.

Domain: loyalty · Spec hash: `34b3b804e13730a9e4ae6646fb93d6ae33826061e2123fd64aadd121221790ac` · Generator: api-factory-v2/0.1.0

## Resources
- `members` — fields: email, full_name, tier, points_balance
- `points_transactions` — fields: member_id, kind, points, note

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
