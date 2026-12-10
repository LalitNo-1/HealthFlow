"""Demo: run a `careflow-sim` scenario from inside the mock-systems service.

The Control Center's "replay scenario" button calls the backend (demo mode only), which proxies
here. The runner then drives the sandbox exactly as the CLI would: sandbox actions emit events to
the backend, and the real worker processes them. One run at a time (scenarios reset the mocks).
"""

from __future__ import annotations

import os
import threading
import uuid
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from mock_systems.sim.runner import Runner, StepResult
from mock_systems.sim.scenarios import SCENARIOS

router = APIRouter(prefix="/admin/scenarios", tags=["admin"])

_RUNS: dict[str, dict[str, Any]] = {}
_LOCK = threading.Lock()
_ACTIVE: dict[str, str | None] = {"run_id": None}
MAX_KEPT_RUNS = 50


def _backend_url() -> str:
    return os.environ.get("CAREFLOW_BACKEND_URL", "http://localhost:8000")


def _self_url() -> str:
    return os.environ.get("MOCK_SELF_URL", "http://localhost:8100")


def make_runner() -> Runner:
    """Overridable in tests (in-process transports)."""
    return Runner(_backend_url(), _self_url(), timeout_s=float(os.environ.get("SIM_STEP_TIMEOUT_S", "45")))


@router.get("")
def list_scenarios() -> list[dict]:
    return [{"name": sc.name, "title": sc.title, "acceptance": sc.acceptance, "bed_id": sc.bed_id,
             "expected": sc.expected, "steps": len(sc.steps)} for sc in SCENARIOS.values()]


class RunRequest(BaseModel):
    requested_by: str | None = Field(default=None, pattern=r"^SYN-STAFF-\d{3,6}$")


def _execute(run_id: str, name: str) -> None:
    run = _RUNS[run_id]

    def on_step(r: StepResult) -> None:
        run["steps"].append(asdict(r))

    try:
        report = make_runner().run(SCENARIOS[name], on_step=on_step)
        run.update(status="passed" if report.ok else "failed", correlation_id=report.correlation_id,
                   encounter_id=report.encounter_id)
    except Exception as exc:  # noqa: BLE001 - report any runner crash to the UI
        run.update(status="error", error=f"{type(exc).__name__}: {str(exc)[:200]}")
    finally:
        run["finished_at"] = datetime.now(UTC).isoformat()
        with _LOCK:
            _ACTIVE["run_id"] = None


@router.post("/{name}/run", status_code=202)
def start_run(name: str, body: RunRequest | None = None, wait: bool = False) -> dict:
    if name not in SCENARIOS:
        raise HTTPException(404, f"unknown scenario; known: {list(SCENARIOS)}")
    with _LOCK:
        if _ACTIVE["run_id"]:
            raise HTTPException(409, f"scenario run {_ACTIVE['run_id']} is still in progress")
        run_id = f"run-{uuid.uuid4().hex[:12]}"
        _ACTIVE["run_id"] = run_id
        sc = SCENARIOS[name]
        _RUNS[run_id] = {"run_id": run_id, "scenario": name, "title": sc.title, "bed_id": sc.bed_id,
                         "status": "running", "total_steps": len(sc.steps), "steps": [],
                         "requested_by": body.requested_by if body else None,
                         "started_at": datetime.now(UTC).isoformat(), "finished_at": None}
        for old in list(_RUNS)[:-MAX_KEPT_RUNS]:
            _RUNS.pop(old, None)
    t = threading.Thread(target=_execute, args=(run_id, name), daemon=True, name=f"scenario-{run_id}")
    t.start()
    if wait:  # tests
        t.join()
    return _RUNS[run_id]


@router.get("/runs/{run_id}")
def get_run(run_id: str) -> dict:
    run = _RUNS.get(run_id)
    if run is None:
        raise HTTPException(404, "unknown run")
    return run


@router.get("/runs")
def list_runs() -> list[dict]:
    return list(reversed(_RUNS.values()))
