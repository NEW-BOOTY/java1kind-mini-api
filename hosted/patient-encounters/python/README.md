Copyright © Devin B. Royal. All Rights Reserved.

# Patient Encounters API

Patients and their clinical encounters.

Domain: healthcare · Spec hash: `bd3541fe9481bba298c84717f204fe87988b84600f6deed1336c8dd7b5a37dc6` · Generator: api-factory-v2/0.1.0

## Resources
- `patients` — fields: mrn, full_name, dob
- `encounters` — fields: patient_id, kind, occurred_on, notes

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
