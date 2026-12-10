"""In-process closed-loop harness: real mock systems app, real backend DB/ingest, real worker
+ LangGraph (SQLite checkpoints), FakeLLM, FakeClock. No network, no API keys."""

from __future__ import annotations

import json
from typing import Any

from fastapi.testclient import TestClient
from mock_systems.main import app as mock_app
from mock_systems.state import STATE, set_clock
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.agents import Deps
from app.checkpoint import make_checkpointer
from app.clock import FakeClock
from app.config import Settings
from app.flags import set_flag
from app.ingest import ingest_event
from app.llm.fake import FakeLLM
from app.models import KILL_SWITCH, ActionReceipt, Case, ExceptionItem, InboundEvent
from app.queue import DbInboxQueue
from app.tools import HospitalSystemsClient
from app.worker import Worker

HOUSEKEEPER = "SYN-STAFF-101"
INSPECTOR = "SYN-STAFF-104"  # SYN-WARD-3A inspector
OPERATOR = "SYN-STAFF-105"


class Harness:
    def __init__(self, engine, tmp_path, llm: FakeLLM | None = None, **overrides: Any) -> None:
        STATE.reset(epoch=1)
        self.mock = TestClient(mock_app)
        cfg = {
            "retry_backoff_seconds": 0,
            "inspection_timeout_seconds": 600,
            "work_order_sla_seconds": 3600,
            "checkpoint_backend": "sqlite",
            "checkpoint_sqlite_path": str(tmp_path / "checkpoints.db"),
        } | overrides
        self.settings = Settings(**cfg)
        self.sf = sessionmaker(bind=engine, expire_on_commit=False)
        self.clock = FakeClock()
        set_clock(self.clock.now)  # mock systems and backend share one timeline
        self.llm = llm or FakeLLM()
        self.tools = HospitalSystemsClient(self.mock, "", max_attempts=self.settings.max_write_attempts, backoff_seconds=0)
        self.deps = Deps.build(self.sf, self.tools, self.llm, self.settings, self.clock)
        self.worker = self.new_worker()
        self._encounters: dict[str, str] = {}
        self.events: list[dict] = []

    def new_worker(self) -> Worker:
        """A fresh worker + graph + checkpointer instance (simulates a process restart)."""
        return Worker(self.deps, DbInboxQueue(self.sf, self.clock), make_checkpointer(self.settings))

    # ---- event sources (through the real mock APIs, then the real ingest) -------------

    def ingest(self, event: dict) -> str:
        with self.sf() as s:
            return ingest_event(s, json.dumps(event).encode(), now=self.clock.now()).status

    def _sandbox(self, path: str, body: dict | None = None, ingest: bool = True) -> dict:
        r = self.mock.post(path, params={"emit": "false"}, json=body)
        assert r.status_code == 200, r.text
        ev = r.json()["event"]
        self.events.append(ev)
        if ingest:
            assert self.ingest(ev) == "accepted"
        return ev

    def encounter(self, bed: str) -> str:
        if bed not in self._encounters:
            self._encounters[bed] = self.mock.get(f"/beds/{bed}").json()["current_encounter_id"]
        return self._encounters[bed]

    def discharge(self, bed: str, notes: str | None = None, ingest: bool = True) -> dict:
        return self._sandbox(f"/ehr/encounters/{self.encounter(bed)}/discharge",
                             {"notes": notes} if notes else None, ingest)

    def vacate(self, bed: str, notes: str | None = None, ingest: bool = True) -> dict:
        self.encounter(bed)
        return self._sandbox(f"/beds/{bed}/vacate", {"notes": notes} if notes else None, ingest)

    def complete(self, bed: str, ingest: bool = True) -> dict:
        wo = self.work_orders(bed)[-1]
        return self._sandbox(f"/housekeeping/work-orders/{wo['work_order_id']}/complete",
                             {"completed_by": HOUSEKEEPER}, ingest)

    def inspect(self, bed: str, passed: bool = True, inspector: str = INSPECTOR, ingest: bool = True) -> dict:
        wo = self.work_orders(bed)[-1]
        body = {"bed_id": bed, "work_order_id": wo["work_order_id"], "inspector_id": inspector, "passed": passed,
                "failure_reasons": [] if passed else ["residue on bed rail"]}
        return self._sandbox("/staff-portal/inspections", body, ingest)

    def faults(self, **kw) -> None:
        assert self.mock.put("/admin/faults", json=kw).status_code == 200

    def kill_switch(self, on: bool) -> None:
        with self.sf() as s:
            set_flag(s, KILL_SWITCH, on, updated_by=f"staff:{OPERATOR}", reason="test")

    # ---- run + observe -----------------------------------------------------------------

    def run(self):
        return self.worker.run_until_idle()

    def case(self, bed: str) -> Case | None:
        with self.sf() as s:
            return s.execute(select(Case).where(Case.bed_id == bed).order_by(Case.created_at.desc())).scalars().first()

    def cases(self, bed: str) -> list[Case]:
        with self.sf() as s:
            return s.execute(select(Case).where(Case.bed_id == bed)).scalars().all()

    def work_orders(self, bed: str) -> list[dict]:
        return self.mock.get("/housekeeping/work-orders", params={"bed_id": bed}).json()

    def bed_status(self, bed: str) -> str:
        return self.mock.get(f"/beds/{bed}").json()["status"]

    def ready_writes(self, bed: str) -> list[dict]:
        return [w for w in self.mock.get("/admin/bed-writes", params={"bed_id": bed}).json()
                if w["requested_status"] == "ready"]

    def exceptions(self, case: Case) -> list[ExceptionItem]:
        with self.sf() as s:
            return s.execute(select(ExceptionItem).where(ExceptionItem.case_id == case.id)).scalars().all()

    def receipts(self, case: Case, action: str | None = None) -> list[ActionReceipt]:
        with self.sf() as s:
            q = select(ActionReceipt).where(ActionReceipt.case_id == case.id)
            if action:
                q = q.where(ActionReceipt.action == action)
            return s.execute(q.order_by(ActionReceipt.created_at)).scalars().all()

    def inbox(self, event_id: str) -> InboundEvent:
        with self.sf() as s:
            return s.execute(select(InboundEvent).where(InboundEvent.event_id == event_id)).scalar_one()

    def turnover_to_inspection(self, bed: str) -> None:
        self.discharge(bed)
        self.vacate(bed)
        self.run()
        self.complete(bed)
        self.run()
