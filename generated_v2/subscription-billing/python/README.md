Copyright © Devin B. Royal. All Rights Reserved.

# Subscription Billing API

Plans and customer subscriptions with lifecycle transitions and renewal-date ordering.

Domain: billing · Spec hash: `dd00218014b56a6c448c9233ae59eb5203918a253eebef95cd1f8aaadfb59fe1` · Generator: api-factory-v2/0.1.0

## Resources
- `plans` — fields: code, name, price_cents, interval
- `subscriptions` — fields: plan_id, customer_email, status, started_on, renews_on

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
