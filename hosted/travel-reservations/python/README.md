Copyright © Devin B. Royal. All Rights Reserved.

# Travel Reservations API

Properties and guest reservations; check-out must follow check-in.

Domain: travel · Spec hash: `502481adca1db98f1589d4946ba6e9c73e496fbae3b7f105954721ce5d61c92a` · Generator: api-factory-v2/0.1.0

## Resources
- `properties` — fields: name, city, rooms
- `reservations` — fields: property_id, guest_email, check_in, check_out, status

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
