Copyright © Devin B. Royal. All Rights Reserved.

# Commerce Cart API

Shopping carts whose total is the computed sum of their items.

Domain: commerce · Spec hash: `62735333baee75017f4c72ff85e43090c868bde5c5e24cf64ebacb8fac62fd45` · Generator: api-factory-v2/0.1.0

## Resources
- `carts` — fields: session_code, status, total_cents
- `cart_items` — fields: cart_id, sku, quantity, line_total_cents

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
