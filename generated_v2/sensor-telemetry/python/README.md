Copyright © Devin B. Royal. All Rights Reserved.

# Sensor Telemetry API

Devices and their metric readings.

Domain: iot · Spec hash: `657f07a206efec3d7c1ef8f165bac525262a8a1213f60d39e4ea980897a3c40e` · Generator: api-factory-v2/0.1.0

## Resources
- `devices` — fields: serial, model, location
- `readings` — fields: device_id, metric, value, recorded_at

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
