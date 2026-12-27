Copyright © Devin B. Royal. All Rights Reserved.

# Library Catalog API

Books and loans; a loan's due date must not precede its loan date.

Domain: education · Spec hash: `a1d30e5c0e6716a314069619525a06e02d616516a82db7b085a8d39aaa0939da` · Generator: api-factory-v2/0.1.0

## Resources
- `books` — fields: isbn, title, author
- `loans` — fields: book_id, borrower_email, loaned_on, due_on, returned_on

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
