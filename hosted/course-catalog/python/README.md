Copyright © Devin B. Royal. All Rights Reserved.

# Course Catalog API

Courses and student enrollments.

Domain: education · Spec hash: `dbfcf3c24d6ea7b3b6ff2be072b21a1182f7873293611821100f6b275f6e223c` · Generator: api-factory-v2/0.1.0

## Resources
- `courses` — fields: code, title, credits
- `enrollments` — fields: course_id, student_email, grade, enrolled_on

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
