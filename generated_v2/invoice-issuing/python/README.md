Copyright © Devin B. Royal. All Rights Reserved.

# Invoice Issuing API

Invoices whose total is the computed sum of their lines, with a payment lifecycle.

Domain: invoicing · Spec hash: `e1f3fd6accb4ecf6762466e636fd57df3557e494e64a3b57d799109d43a937e5` · Generator: api-factory-v2/0.1.0

## Resources
- `invoices` — fields: invoice_number, customer, status, issued_on, total_cents
- `invoice_lines` — fields: invoice_id, description, amount_cents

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
