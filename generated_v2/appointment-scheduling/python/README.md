Copyright © Devin B. Royal. All Rights Reserved.

# Appointment Scheduling API

Providers and appointments; an appointment must end after it starts.

Domain: healthcare · Spec hash: `41c6ae41401906e600e2d6768b76de2fa7fafee4723785556162a7474c33e655` · Generator: api-factory-v2/0.1.0

## Resources
- `providers` — fields: name, specialty
- `appointments` — fields: provider_id, patient_email, starts_at, ends_at, status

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
