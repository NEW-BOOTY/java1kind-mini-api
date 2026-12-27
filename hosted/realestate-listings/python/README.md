Copyright © Devin B. Royal. All Rights Reserved.

# Real Estate Listings API

Property listings with a sales lifecycle and scheduled showings.

Domain: realestate · Spec hash: `5065a440966770fe6e75d69a082b98e09380533724993c6be321591c7940e144` · Generator: api-factory-v2/0.1.0

## Resources
- `listings` — fields: mls_number, address, price_cents, status
- `showings` — fields: listing_id, agent, scheduled_at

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
