Copyright © Devin B. Royal. All Rights Reserved.

# Shipment Tracking API

Shipments with a delivery status flow.

Domain: logistics · Spec hash: `ea54b2433f311b5ed54cfe39d46cfb1b74269b912bc8554f876887a5b94bc782` · Generator: api-factory-v2/0.1.0

## Resources
- `shipments` — fields: tracking_code, origin, destination, status, shipped_on, delivered_on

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
