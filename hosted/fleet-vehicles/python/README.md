Copyright © Devin B. Royal. All Rights Reserved.

# Fleet Vehicles API

Vehicles and their maintenance history.

Domain: logistics · Spec hash: `e251ad0089703b4a097abecc8449b17f4def31b0b48cd769c0d764c74051ed5e` · Generator: api-factory-v2/0.1.0

## Resources
- `vehicles` — fields: vin, make, odometer_km
- `maintenance_records` — fields: vehicle_id, service_kind, odometer_km, serviced_on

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
