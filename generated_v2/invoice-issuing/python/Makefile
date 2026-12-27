# VM FIX 2026-11-24 (second change; Makefile.orig keeps the original):
# test target uses the package venv interpreter, mirroring build —
# bare `pytest` is not on the systemd service PATH (Error 127).
.PHONY: install build test run docker-build docker-run

install:
	python3 -m venv .venv
	. .venv/bin/activate && pip install -r requirements.txt

build:
	@test -x .venv/bin/python || python3 -m venv .venv
	.venv/bin/python -m pip install -r requirements.txt
	.venv/bin/python -m compileall -q app
	API_KEY=${API_KEY:-dev-change-me} .venv/bin/python -c "import app.main; print('build ok: app.main imports cleanly')"

test:
	@test -x .venv/bin/python || python3 -m venv .venv
	.venv/bin/python -m pip install -r requirements.txt
	.venv/bin/python -m pytest tests/ -q

run:
	uvicorn app.main:app --port 8000

docker-build:
	docker build -t generated-python-api .

docker-run:
	docker compose up --build
