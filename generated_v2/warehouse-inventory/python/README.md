Copyright © Devin B. Royal. All Rights Reserved.

# Warehouse Inventory API

Warehouses and their stock items with quantities and reorder levels.

Domain: inventory · Spec hash: `8d2cd1bea937a1ce40eef4bd2826fae808da16250c04e5acaab897152d6527a0` · Generator: api-factory-v2/0.1.0

## Resources
- `warehouses` — fields: code, name, capacity
- `stock_items` — fields: warehouse_id, sku, quantity, reorder_level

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
