VENV := .venv
PY := $(VENV)/bin/python
SIM := $(VENV)/bin/careflow-sim

.PHONY: venv frontend-install frontend-dev test test-common test-backend test-mocks test-frontend up down logs reset-db sim-list sim-dry demo demo-local demo-gate demo-gate-live worker

venv:
	python3 -m venv $(VENV)
	$(PY) -m pip install -q --upgrade pip
	$(PY) -m pip install -q -e common -e "backend[dev]" -e "mock_systems[dev]"

frontend-install:
	cd frontend && npm ci --no-audit --no-fund

# Vite dev server on :5173, proxying /api to the backend (override with CAREFLOW_BACKEND_URL).
frontend-dev:
	cd frontend && npx vite

test: test-common test-backend test-mocks test-frontend

test-common:
	cd common && ../$(PY) -m pytest

test-backend:
	cd backend && ../$(PY) -m pytest

test-mocks:
	cd mock_systems && ../$(PY) -m pytest

test-frontend:
	cd frontend && npx tsc -b --noEmit && npx vitest run

up:
	docker compose up --build -d
	@echo "control center: http://localhost:8080   backend: http://localhost:8000/docs   mocks: http://localhost:8100/docs"

down:
	docker compose down

logs:
	docker compose logs -f backend worker mock-systems

reset-db:
	docker compose down -v

sim-list:
	$(SIM) list

sim-dry:
	$(SIM) run all --dry-run

# Run every acceptance scenario against the running stack (make up first).
demo:
	$(SIM) run all

# The whole stack as host processes (no Docker): SQLite, FakeLLM, demo timeouts. Ctrl-C stops it.
demo-local:
	scripts/run_local_demo.sh

# Phase 5 demo gate: replay every scenario + soak in-process, check the hard rules from both
# sides, write reports/kpi-baseline.md and reports/demo-gate.json. No servers needed.
demo-gate:
	$(PY) scripts/demo_gate.py

# The same gate against a running stack (make demo-local or make up). The soak is in-process
# only; with make demo-local the services' log files in .demo/ are scanned too.
demo-gate-live:
	$(PY) scripts/demo_gate.py --live $(if $(wildcard .demo/*.log),--log-files $(wildcard .demo/*.log))

# Run the agent worker on the host (outside Docker), e.g. against `make up` services.
worker:
	cd backend && ../$(PY) -m app.worker
