Copyright © Devin B. Royal. All Rights Reserved.

# Carbon Ledger API

Emission sources and recorded CO2 output.

Domain: sustainability · Spec hash: `34dfce2c5af4ad0c8a6f3e7d1971d449a1c497e46aed2a72b48f2a7e7aaed8a9` · Generator: api-factory-v2/0.1.0

## Resources
- `emission_sources` — fields: name, category
- `emission_records` — fields: source_id, co2_kg, recorded_on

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
