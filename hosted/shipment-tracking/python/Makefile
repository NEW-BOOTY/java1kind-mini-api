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
	pytest tests/ -q

run:
	uvicorn app.main:app --port 8000

docker-build:
	docker build -t generated-python-api .

docker-run:
	docker compose up --build
