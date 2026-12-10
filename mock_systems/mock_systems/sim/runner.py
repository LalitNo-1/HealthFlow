"""Executes scenarios against the live stack and records every emitted event."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
from careflow_common.events import build_event
from careflow_common.ids import new_correlation_id

from mock_systems.seed import build_seed
from mock_systems.sim.scenarios import Scenario, Step


def _subst(value: Any, encounter: str | None) -> Any:
    if isinstance(value, str):
        return value.replace("{encounter}", encounter or "")
    if isinstance(value, dict):
        return {k: _subst(v, encounter) for k, v in value.items()}
    return value


@dataclass
class StepResult:
    index: int
    op: str
    status: str  # PASS | FAIL | SKIP | DRY
    detail: str = ""


@dataclass
class RunReport:
    scenario: str
    correlation_id: str
    results: list[StepResult] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    encounter_id: str | None = None

    @property
    def ok(self) -> bool:
        return all(r.status in ("PASS", "DRY") for r in self.results)


class StepFailed(Exception):
    pass


class Runner:
    def __init__(
        self,
        backend_url: str,
        mock_url: str,
        *,
        dry_run: bool = False,
        timeout_s: float = 20.0,
        poll_s: float = 0.5,
        client: httpx.Client | None = None,
        pump: Callable[[], None] | None = None,
        auth_persona: str | None = None,
    ) -> None:
        self.backend = backend_url.rstrip("/")
        self.mock = mock_url.rstrip("/")
        self.dry_run = dry_run
        self.timeout_s = timeout_s
        self.poll_s = poll_s
        self.http = client or httpx.Client(timeout=10.0)
        # Tests: called between steps and while polling, to drive an in-process worker
        # deterministically instead of waiting for a real one.
        self.pump = pump
        # Backend control/read APIs need a signed-in user (Phase 3). Locally the runner signs in
        # as a synthetic persona via the backend's dev login; event ingestion stays machine-to-machine.
        self.auth_persona = auth_persona or os.environ.get("CAREFLOW_SIM_PERSONA", "SYN-STAFF-904")
        self._token: str | None = None

    # --- public -----------------------------------------------------------------------

    def run(
        self, scenario: Scenario, *, reset_mocks: bool = True, on_step: Callable[[StepResult], None] | None = None
    ) -> RunReport:
        report = RunReport(scenario=scenario.name, correlation_id=new_correlation_id())
        if reset_mocks and not self.dry_run:
            self._req("POST", f"{self.mock}/admin/reset")
        # Capture the bed's current (synthetic) encounter now: it changes on every mock reset
        # and disappears from the bed once it is vacated.
        if self.dry_run:
            report.encounter_id = build_seed().beds[scenario.bed_id].current_encounter_id
        else:
            report.encounter_id = self._req("GET", f"{self.mock}/beds/{scenario.bed_id}").json()["current_encounter_id"]
        failed = False
        for i, step in enumerate(scenario.steps, start=1):
            if failed and not step.always:
                report.results.append(StepResult(i, step.op, "SKIP", "earlier step failed"))
                if on_step:
                    on_step(report.results[-1])
                continue
            try:
                detail = self._execute(step, report)
                if self.pump and not self.dry_run:
                    self.pump()
                report.results.append(StepResult(i, step.op, "DRY" if self.dry_run else "PASS", detail))
            except (StepFailed, httpx.HTTPError) as exc:
                failed = True
                report.results.append(StepResult(i, step.op, "FAIL", f"{type(exc).__name__}: {exc}"))
            if on_step:
                on_step(report.results[-1])
        return report

    def replay(self, events: list[dict[str, Any]], *, delay_s: float = 0.0) -> list[tuple[str, int]]:
        out = []
        for ev in events:
            resp = self._post_event(ev)
            out.append((ev.get("event_id", "?"), resp))
            if delay_s:
                time.sleep(delay_s)
        return out

    # --- internals --------------------------------------------------------------------

    def _login(self) -> None:
        r = self.http.post(f"{self.backend}/auth/dev-login", json={"staff_id": self.auth_persona})
        if r.status_code != 200:
            raise StepFailed(f"backend sign-in as {self.auth_persona} failed: {r.status_code} {r.text[:200]}")
        self._token = r.json()["access_token"]

    def _req(self, method: str, url: str, **kw) -> httpx.Response:
        to_backend = url.startswith(self.backend + "/")
        if to_backend and self._token:
            kw["headers"] = {**kw.get("headers", {}), "Authorization": f"Bearer {self._token}"}
        resp = self.http.request(method, url, **kw)
        if to_backend and resp.status_code == 401 and self.auth_persona:
            self._login()
            kw["headers"] = {**kw.get("headers", {}), "Authorization": f"Bearer {self._token}"}
            resp = self.http.request(method, url, **kw)
        if resp.status_code >= 400:
            raise StepFailed(f"{method} {url} -> {resp.status_code} {resp.text[:200]}")
        return resp

    def _post_event(self, event: dict[str, Any]) -> int:
        if self.dry_run:
            return 0
        resp = self.http.post(
            f"{self.backend}/events", json=event, headers={"x-correlation-id": event.get("correlation_id", "")}
        )
        return resp.status_code

    def _record(self, report: RunReport, result: dict[str, Any]) -> str:
        ev = result.get("event")
        if ev:
            report.events.append(ev)
        if not self.dry_run and result.get("emitted") is False:
            raise StepFailed(f"event built but backend did not accept it: {json.dumps({k: v for k, v in result.items() if k != 'event'})}")
        return f"event {ev['event_type']} {ev['event_id']}" if ev else ""

    def _open_work_order(self, bed_id: str) -> dict[str, Any] | None:
        wos = self._req("GET", f"{self.mock}/housekeeping/work-orders", params={"bed_id": bed_id}).json()
        open_wos = [w for w in wos if w["status"] in ("open", "in_progress")]
        return open_wos[-1] if open_wos else (wos[-1] if wos else None)

    def _sandbox(self, path: str, body: dict[str, Any], report: RunReport, describe: str) -> str:
        if self.dry_run:
            return f"would POST {path} ({describe})"
        result = self._req("POST", f"{self.mock}{path}", params={"emit": "true"}, json=body).json()
        return self._record(report, result)

    def _execute(self, step: Step, report: RunReport) -> str:
        a = step.args
        corr = report.correlation_id
        match step.op:
            case "discharge":
                body = {"correlation_id": corr} | ({"notes": a["notes"]} if a.get("notes") else {})
                if not report.encounter_id:
                    raise StepFailed(f"bed {a['bed_id']} has no encounter to discharge")
                return self._sandbox(f"/ehr/encounters/{report.encounter_id}/discharge", body, report, "discharge_confirmed")
            case "vacate":
                body = {"correlation_id": corr} | ({"notes": a["notes"]} if a.get("notes") else {})
                return self._sandbox(f"/beds/{a['bed_id']}/vacate", body, report, "vacancy_confirmed")
            case "complete_cleaning":
                if self.dry_run:
                    return "would complete the bed's open work order (cleaning_completed)"
                wo = self._open_work_order(a["bed_id"])
                if not wo:
                    raise StepFailed("no work order to complete")
                return self._sandbox(
                    f"/housekeeping/work-orders/{wo['work_order_id']}/complete",
                    {"completed_by": a["completed_by"]},
                    report,
                    "cleaning_completed",
                )
            case "inspect":
                if self.dry_run:
                    return f"would record inspection passed={a['passed']}"
                wo = self._open_work_order(a["bed_id"])
                if not wo:
                    raise StepFailed("no work order to inspect")
                body = {
                    "bed_id": a["bed_id"],
                    "work_order_id": wo["work_order_id"],
                    "inspector_id": a["inspector_id"],
                    "passed": a["passed"],
                    "failure_reasons": a.get("failure_reasons", []),
                    "correlation_id": corr,
                }
                return self._sandbox("/staff-portal/inspections", body, report, "inspection")
            case "emit":
                ev = build_event(a["event_type"], _subst(a["payload"], report.encounter_id),
                                 source=a.get("source"), correlation_id=corr)
                ev.update(a.get("overrides", {}))
                report.events.append(ev)
                code = self._post_event(ev)
                want = a.get("expect_status")
                if not self.dry_run and want is not None and code != want:
                    raise StepFailed(f"expected HTTP {want}, got {code}")
                if not self.dry_run and want is None and code >= 400:
                    raise StepFailed(f"backend rejected event: HTTP {code}")
                return f"event {ev['event_type']} {ev['event_id']} -> {code or 'dry'}"
            case "resend":
                if self.dry_run:
                    return "would re-POST the most recent event with the same event_id"
                if not report.events:
                    raise StepFailed("nothing to resend")
                ev = report.events[-1]
                code = self._post_event(ev)
                report.events.append(ev)
                return f"resent {ev['event_id']} -> {code or 'dry'}"
            case "set_faults":
                if self.dry_run:
                    return f"would set faults {a}"
                self._req("PUT", f"{self.mock}/admin/faults", json=a)
                return f"faults={a}"
            case "set_flag":
                if self.dry_run:
                    return f"would set {a['key']}={a['enabled']}"
                self._req(
                    "PUT",
                    f"{self.backend}/control/flags/{a['key']}",
                    json={"enabled": a["enabled"], "updated_by": a["updated_by"], "reason": "scenario"},
                )
                return f"{a['key']}={a['enabled']}"
            case "wait":
                if self.pump:
                    for _ in range(3):
                        self.pump()
                elif not self.dry_run:
                    time.sleep(a["seconds"])
                return f"waited {a['seconds']}s"
            case "wait_for_work_order":
                if self.dry_run:
                    return "would wait for a work order"
                deadline = time.monotonic() + a.get("timeout_s", self.timeout_s)
                while time.monotonic() < deadline:
                    wo = self._open_work_order(a["bed_id"])
                    if wo:
                        return f"work order {wo['work_order_id']}"
                    self._idle()
                raise StepFailed("timed out waiting for a work order (is the agent loop running? Phase 2+)")
            case "expect":
                return "would check expectation" if self.dry_run else self._expect(a)
            case _:
                raise StepFailed(f"unknown op {step.op}")

    def _expect(self, a: dict[str, Any]) -> str:
        deadline = time.monotonic() + a.get("within_s", 0)
        while True:
            ok, observed = self._check(a)
            if ok:
                return f"{a['check']} ok ({observed})"
            if time.monotonic() >= deadline:
                raise StepFailed(f"{a['check']} failed: observed {observed!r}, wanted {a}")
            self._idle()

    def _idle(self) -> None:
        if self.pump:
            self.pump()
        time.sleep(self.poll_s)

    def _check(self, a: dict[str, Any]) -> tuple[bool, Any]:
        bed = a["bed_id"]
        match a["check"]:
            case "bed_status":
                observed = self._req("GET", f"{self.mock}/beds/{bed}").json()["status"]
            case "work_order_count":
                observed = len(self._req("GET", f"{self.mock}/housekeeping/work-orders", params={"bed_id": bed}).json())
            case "work_order_category":
                wo = self._open_work_order(bed)
                observed = wo["cleaning_category"] if wo else None
            case "case_state" | "case_stage" | "case_escalation":
                cases = self._req("GET", f"{self.backend}/cases", params={"bed_id": bed, "limit": 1}).json()
                field_name = {"case_state": "state", "case_stage": "stage", "case_escalation": "escalation_reason"}[a["check"]]
                observed = cases[0][field_name] if cases else None
            case "no_ready_writes":
                writes = self._req("GET", f"{self.mock}/admin/bed-writes", params={"bed_id": bed}).json()
                observed = sum(1 for w in writes if w["requested_status"] == "ready")
                return observed == 0, observed
            case other:
                raise StepFailed(f"unknown check {other}")
        if "equals" in a:
            return observed == a["equals"], observed
        return observed != a["not_equals"], observed
