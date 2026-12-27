Copyright © Devin B. Royal. All Rights Reserved.

# Webhook Subscriptions API

Webhook endpoints and their delivery attempts.

Domain: webhooks · Spec hash: `bc1badb1f39e40d58b93db74264ad13acb9c87c6a8ace1f4ca674b3fe16e103f` · Generator: api-factory-v2/0.1.0

## Resources
- `endpoints` — fields: url, secret_hint, active
- `deliveries` — fields: endpoint_id, event_type, status_code, delivered_at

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
