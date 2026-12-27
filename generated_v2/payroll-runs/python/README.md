Copyright © Devin B. Royal. All Rights Reserved.

# Payroll Runs API

Employees and payslips with period ordering.

Domain: hr · Spec hash: `8c6c1f49a011f37819f96a802fd25aa4a0819b35190920e38547c284bd4dfd95` · Generator: api-factory-v2/0.1.0

## Resources
- `employees` — fields: employee_code, full_name, salary_cents
- `payslips` — fields: employee_id, period_start, period_end, gross_cents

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
