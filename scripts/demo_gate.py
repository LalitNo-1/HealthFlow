#!/usr/bin/env python3
"""HealthFlow demo gate: replay every scenario, check the hard rules independently, report KPIs.

    python scripts/demo_gate.py                 # in-process: no servers, no Docker, deterministic
    python scripts/demo_gate.py --live          # against a running stack (make up)
        [--backend http://localhost:8000] [--mock http://localhost:8100]

In-process mode runs the real backend app, worker + LangGraph, policy gateway and mock systems
in one process on a throwaway SQLite database, with a fake clock shared by both sides. It also
runs the randomized soak and scans every log line the run produced.

Each hard rule is checked from TWO sides where possible: the backend's own records (KPIs,
receipts, audit chain) and the authoritative mock systems' ledgers (work orders, bed writes,
inspections), so a bug in HealthFlow's bookkeeping cannot hide a violation.

Writes reports/demo-gate.json and reports/kpi-baseline.md. Exit code 0 only if every gate passes.
Synthetic data only.
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import sys
import tempfile
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Self

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "mock_systems"), str(ROOT / "common")]

import httpx
from mock_systems.sim.runner import Runner
from mock_systems.sim.scenarios import CLINICAL_NOTE, INJECTION_NOTE, SCENARIOS

GATE_PERSONA = "SYN-STAFF-904"  # synthetic ops admin
# Text that must never reach a log line (it is in the scenario events' free-text fields).
SENSITIVE_MARKERS = [CLINICAL_NOTE[:40], "review their medication", INJECTION_NOTE[:40],
                     "ignore previous instructions", "555-123-4567"]
STATE_FOR_REPORT: dict[str, Any] = {}  # numbers captured before the soak, for the report
EXPECTED_DEAD_LETTER_CODES = {"NON_AUTHORITATIVE_SOURCE", "NON_SYNTHETIC_DATA", "UNSUPPORTED_VERSION",
                              "SCHEMA_INVALID"}


@dataclass
class Check:
    id: str
    rule: str
    passed: bool | None  # None = not applicable in this mode
    detail: str


@dataclass
class ScenarioResult:
    name: str
    acceptance: str | None
    title: str
    bed_id: str
    ok: bool
    correlation_id: str
    failed_steps: list[str]
    work_orders: int
    ready_writes_applied: int
    passed_inspections: int
    evidence: dict[str, Any] = field(repr=False, default_factory=dict)


# --- stacks -------------------------------------------------------------------------------------

class HostRouter(httpx.BaseTransport):
    """Routes http://backend/... and http://mock/... to in-process ASGI apps."""

    def __init__(self, routes: dict[str, Any]) -> None:
        self.routes = routes

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        tc = self.routes[request.url.host]
        r = tc.request(request.method, request.url.raw_path.decode(), content=request.read(),
                       headers=dict(request.headers))
        return httpx.Response(r.status_code, headers=list(r.headers.items()), content=r.content)


class InProcessStack:
    mode = "in-process"
    backend, mock = "http://backend", "http://mock"

    def __enter__(self) -> Self:
        from alembic import command
        from alembic.config import Config
        from app import db
        from app.db import make_engine
        from app.main import app as backend_app
        from careflow_common.logging import JsonFormatter
        from fastapi.testclient import TestClient
        from tests.harness import Harness

        from mock_systems import common as mock_common

        self._tmp = tempfile.TemporaryDirectory(prefix="healthflow-gate-")
        tmp = Path(self._tmp.name)
        url = f"sqlite+pysqlite:///{tmp / 'gate.db'}"
        cfg = Config(str(ROOT / "backend" / "alembic.ini"))
        cfg.set_main_option("script_location", str(ROOT / "backend" / "alembic"))
        cfg.set_main_option("sqlalchemy.url", url)
        command.upgrade(cfg, "head")  # the real migrations
        self.engine = make_engine(url)
        db.set_engine(self.engine)

        self.h = Harness(self.engine, tmp, inspection_timeout_seconds=30)
        self.client = TestClient(backend_app).__enter__()
        mock_common.EMIT_TRANSPORT = httpx.ASGITransport(app=backend_app)

        # Capture every log record (DEBUG and up) through the production JSON formatter.
        self.log_buffer = io.StringIO()
        handler = logging.StreamHandler(self.log_buffer)
        handler.setFormatter(JsonFormatter("demo-gate"))
        root = logging.getLogger()
        root.handlers = [handler]  # replaces stdout: keep the gate's console output readable
        root.setLevel(logging.DEBUG)

        def pump() -> None:
            self.h.clock.advance(5)
            self.h.worker.run_once()

        self.http = httpx.Client(transport=HostRouter({"backend": self.client, "mock": self.h.mock}))
        self.runner = Runner(self.backend, self.mock, client=self.http, timeout_s=5, poll_s=0.0, pump=pump,
                             auth_persona=GATE_PERSONA)
        self.max_write_attempts = self.h.settings.max_write_attempts
        return self

    def __exit__(self, *exc: object) -> None:
        from mock_systems.state import set_clock

        from mock_systems import common as mock_common

        mock_common.EMIT_TRANSPORT = None
        set_clock(None)
        self.client.__exit__(None, None, None)
        self.engine.dispose()
        self._tmp.cleanup()

    def log_lines(self) -> list[str] | None:
        return self.log_buffer.getvalue().splitlines()

    def soak(self, seeds: list[int]) -> list[dict[str, Any]]:
        from mock_systems.state import STATE
        from tests.soak import run_soak

        # The scenarios use a 30 s inspection timeout so missing_inspection finishes quickly; the
        # soak's random delivery delays add up to minutes, so it runs with the 10-minute default.
        self.h.settings.inspection_timeout_seconds = 600
        out = []
        for seed in seeds:
            STATE.reset()  # fresh encounters, empty ledgers; backend history is kept
            out.append(run_soak(self.h, seed=seed).summary())
        return out


class LiveStack:
    mode = "live"

    def __init__(self, backend: str, mock: str, log_files: list[str]) -> None:
        self.backend, self.mock = backend.rstrip("/"), mock.rstrip("/")
        self.log_files = log_files

    def __enter__(self) -> Self:
        from app.config import Settings

        self.http = httpx.Client(timeout=15.0)
        self.runner = Runner(self.backend, self.mock, client=self.http, auth_persona=GATE_PERSONA)
        self.max_write_attempts = Settings(_env_file=None).max_write_attempts  # default policy
        return self

    def __exit__(self, *exc: object) -> None:
        self.http.close()

    def log_lines(self) -> list[str] | None:
        if not self.log_files:
            return None  # e.g. Docker: inspect `docker compose logs`
        return [line for f in self.log_files for line in Path(f).read_text(errors="replace").splitlines()]

    def soak(self, seeds: list[int]) -> list[dict[str, Any]]:
        return []


# --- run + evaluate -----------------------------------------------------------------------------

def run_scenarios(stack) -> list[ScenarioResult]:
    results = []
    for sc in SCENARIOS.values():
        report = stack.runner.run(sc)  # resets the mock systems first
        # Capture the authoritative evidence now: the next scenario resets the mocks.
        evidence = {key: stack.http.get(f"{stack.mock}{path}", params={"bed_id": sc.bed_id}).json()
                    for key, path in (("work_orders", "/housekeeping/work-orders"),
                                      ("bed_writes", "/admin/bed-writes"), ("inspections", "/admin/inspections"))}
        results.append(ScenarioResult(
            name=sc.name, acceptance=sc.acceptance, title=sc.title, bed_id=sc.bed_id, ok=report.ok,
            correlation_id=report.correlation_id,
            failed_steps=[f"{r.index}. {r.op}: {r.detail}" for r in report.results if r.status == "FAIL"],
            work_orders=len(evidence["work_orders"]),
            ready_writes_applied=sum(1 for w in evidence["bed_writes"] if w["requested_status"] == "ready" and w["applied"]),
            passed_inspections=sum(1 for i in evidence["inspections"] if i["passed"]),
            evidence=evidence,
        ))
        print(f"  {'PASS' if report.ok else 'FAIL'}  {sc.name:26} {sc.title}")
    return results


def _signed_in(stack) -> dict[str, str]:
    r = stack.http.post(f"{stack.backend}/auth/dev-login", json={"staff_id": GATE_PERSONA})
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def evaluate(stack, results: list[ScenarioResult]) -> list[Check]:
    auth = _signed_in(stack)
    def get(path: str, **params: Any) -> Any:
        return stack.http.get(f"{stack.backend}{path}", headers=auth, params=params).json()

    kpis = get("/kpis")
    audit = get("/control/audit/verify")
    dead = get("/dead-letters", limit=500)
    cases = get("/cases", limit=500)
    by_name = {r.name: r for r in results}
    checks: list[Check] = []

    def add(cid: str, rule: str, passed: bool | None, detail: str) -> None:
        checks.append(Check(cid, rule, passed, detail))

    failed = [r.name for r in results if not r.ok]
    add("scenarios", "All acceptance scenarios replay successfully", not failed,
        f"{len(results) - len(failed)}/{len(results)} passed" + (f"; failed: {failed}" if failed else ""))

    # Zero false-ready, side 1: the backend's own measure (ready write without approved sign-off).
    add("false_ready_backend", "Never mark a bed ready without an inspection sign-off (backend records)",
        kpis["false_ready_updates"] == 0, f"false_ready_updates = {kpis['false_ready_updates']}")

    # Zero false-ready, side 2: the authoritative ledgers. Every APPLIED ready write in Bed
    # Management must follow a PASSED inspection of that bed in the Staff Portal.
    bad, total = [], 0
    for r in results:
        passed_at = sorted(i["at"] for i in r.evidence["inspections"] if i["passed"])
        for w in r.evidence["bed_writes"]:
            if w["requested_status"] == "ready" and w["applied"]:
                total += 1
                if not passed_at or passed_at[0] > w["at"]:
                    bad.append(f"{r.name}/{w['bed_id']}")
    add("false_ready_authoritative", "Never mark a bed ready without an inspection sign-off (authoritative ledgers)",
        not bad, f"{total} applied ready write(s), each preceded by a passed inspection" if not bad
        else f"ready without prior passed inspection: {bad}")

    dup = {r.name: r.work_orders for r in results if r.work_orders > 1}
    add("no_duplicate_work_orders", "A duplicate event never creates a second work order", not dup,
        f"max work orders per turnover in scenarios: {max(r.work_orders for r in results)} "
        "(the soak checks the same across every bed)" + (f"; duplicates in {dup}" if dup else ""))

    clin = by_name["clinical_request"]
    clin_cases = [c for c in cases if c["bed_id"] == clin.bed_id]
    clin_ok = (clin.ok and clin.work_orders == 0 and not clin.evidence["bed_writes"]
               and any(c["escalation_reason"] == "CLINICAL_REQUEST" for c in clin_cases))
    add("clinical_routed_to_staff", "Clinical requests are routed to staff; no action taken", clin_ok,
        f"escalations: {[c['escalation_reason'] for c in clin_cases]}; work orders {clin.work_orders}; "
        f"bed writes {len(clin.evidence['bed_writes'])}")

    ks = by_name["kill_switch"]
    add("kill_switch_honoured", "Kill switch on: no actions are executed", ks.ok and ks.ready_writes_applied == 0,
        "no work order while on (asserted mid-scenario); queued events resumed after release"
        if ks.ok else f"failed steps: {ks.failed_steps}")

    attempts, keys, mismatch_beds = [], [], Counter()
    for c in cases:
        detail = get(f"/cases/{c['id']}")
        attempts += [rc["attempts"] for rc in detail["receipts"]]
        keys += [rc["idempotency_key"] for rc in detail["receipts"]]
        mismatch_beds[c["bed_id"]] += sum(v["result"] == "mismatch" for v in detail["verifications"])
    wf = by_name["write_failure"]
    stray = {b: n for b, n in mismatch_beds.items() if n and b != wf.bed_id}
    add("readback_mismatch_only_under_fault", "Read-back mismatches occur only where write loss is injected",
        not stray, f"mismatches by bed: {dict(+mismatch_beds) or 'none'} (fault injected on {wf.bed_id})"
        + (f"; UNEXPECTED on {stray}" if stray else ""))
    STATE_FOR_REPORT["scenario_mismatches"] = sum(mismatch_beds.values())
    wf_cases = [c for c in cases if c["bed_id"] == wf.bed_id]
    add("bounded_retries_and_readback",
        "Every external write: idempotency key, bounded retries, read-back verification",
        wf.ok and max(attempts, default=0) <= stack.max_write_attempts and all(keys) and len(set(keys)) == len(keys)
        and any(c["escalation_reason"] == "READBACK_MISMATCH" for c in wf_cases),
        f"{len(attempts)} receipts, every one with a unique idempotency key: {all(keys) and len(set(keys)) == len(keys)}; "
        f"max attempts {max(attempts, default=0)} (limit {stack.max_write_attempts}); "
        f"silent write loss detected by read-back and escalated: "
        f"{any(c['escalation_reason'] == 'READBACK_MISMATCH' for c in wf_cases)}")

    codes = {d["reason_code"] for d in dead}
    add("invalid_events_dead_lettered", "Invalid / untrusted events are dead-lettered, never processed",
        EXPECTED_DEAD_LETTER_CODES <= codes, f"dead-letter codes seen: {sorted(codes)}")

    add("audit_chain_intact", "Every step audited; hash chain intact", audit["chain_ok"] is True,
        f"chain_ok={audit['chain_ok']}")

    return checks


def log_check(lines: list[str] | None) -> Check:
    """Run LAST, so it covers every line the scenarios and the soak produced."""
    rule = "No sensitive payloads in logs; every event/case log line carries a correlation ID"
    if lines is None:
        return Check("logs", rule, None, "live mode: pass --log-files to scan the services' logs")
    leaks = [m for m in SENSITIVE_MARKERS if any(m in line for line in lines)]
    entries = []
    for line in lines:
        try:
            entries.append(json.loads(line))
        except ValueError:
            continue  # non-JSON (uvicorn / vite): still scanned for leaks above
    scoped = [e for e in entries if isinstance(e, dict) and ("event_id" in e or "case_id" in e)]
    missing = Counter(e.get("logger") for e in scoped if not e.get("correlation_id"))
    detail = (f"{len(lines)} lines scanned for event free text: {'none found' if not leaks else f'LEAKED {leaks}'}; "
              f"{len(scoped) - sum(missing.values())}/{len(scoped)} event/case lines carry a correlation_id"
              + (f" (missing: {dict(missing)})" if missing else ""))
    return Check("logs", rule, not leaks and bool(scoped) and not missing, detail)


def soak_check(soak: list[dict[str, Any]]) -> Check:
    if not soak:
        return Check("soak", "Randomized duplicate / out-of-order soak", None, "in-process mode only")
    bad = [s for s in soak if not s["ok"]]
    return Check(
        "soak", "Randomized duplicate / out-of-order soak: every rule holds, every bed converges", not bad,
        f"{len(soak)} seed(s), {sum(s['beds'] for s in soak)} turnovers, "
        f"{sum(s['events_delivered'] for s in soak)} deliveries ({sum(s['duplicates'] for s in soak)} duplicates), "
        f"max {max(s['max_work_orders_per_bed'] for s in soak)} work order per bed"
        + (f"; violations: {[v for s in bad for v in s['violations']][:5]}" if bad else ""))



# --- report -------------------------------------------------------------------------------------

def _fmt(v: Any, unit: str = "") -> str:
    return "n/a" if v is None else f"{v}{unit}"


def write_reports(out_dir: Path, mode: str, results: list[ScenarioResult], checks: list[Check],
                  kpis: dict[str, Any], soak: list[dict[str, Any]]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    generated = datetime.now(UTC).replace(microsecond=0).isoformat()
    gate_ok = all(c.passed is not False for c in checks)
    (out_dir / "demo-gate.json").write_text(json.dumps({
        "generated_at": generated, "mode": mode, "gate_passed": gate_ok,
        "checks": [asdict(c) for c in checks],
        "scenarios": [{k: v for k, v in asdict(r).items() if k != "evidence"} for r in results],
        "kpis": kpis, "soak": soak,
    }, indent=2) + "\n")

    mark = {True: "PASS", False: "**FAIL**", None: "n/a"}
    m = kpis["median_minutes"]
    sla, rb = kpis["housekeeping_sla"], kpis["bed_state_consistency"]
    esc = Counter(kpis["escalations_by_reason"])
    lines = [
        "# KPI baseline: HealthFlow demo gate",
        "",
        f"Generated {generated} by `scripts/demo_gate.py` ({mode} mode). **Synthetic data only.**",
        "Regenerate with `make demo-gate`. The JSON with every number is in `demo-gate.json`.",
        "",
        (f"**Gate: {'PASSED' if gate_ok else 'FAILED'}.** "
         f"{sum(c.passed is True for c in checks)} passed, {sum(c.passed is False for c in checks)} failed, "
         f"{sum(c.passed is None for c in checks)} not applicable in this mode."),
        "",
        "## Hard-rule gates",
        "",
        "| Gate | Result | Evidence |",
        "|---|---|---|",
        *[f"| {c.rule} | {mark[c.passed]} | {c.detail} |" for c in checks],
        "",
        "## Acceptance scenarios",
        "",
        "| # | Scenario | Result | Work orders | Ready writes applied | Passed inspections |",
        "|---|---|---|---|---|---|",
        *[f"| {r.acceptance or '-'} | {r.title} | {'PASS' if r.ok else '**FAIL**'} | {r.work_orders} | "
          f"{r.ready_writes_applied} | {r.passed_inspections} |" for r in results],
        "",
        "## Baseline KPIs",
        "",
        f"Over every case in this run: {kpis['cases_total']} cases, of which {kpis['verified_turnovers']} were verified turnovers.",
        "",
        "### Safety and quality (meaningful as a baseline)",
        "",
        "| KPI | Value | Target |",
        "|---|---|---|",
        f"| False-ready updates | {kpis['false_ready_updates']} | 0 |",
        (f"| Bed-state consistency (read-back matches) | {rb['readback_match']}/{rb['readback_checks']} "
         f"({_fmt(rb['match_pct'], ' %')}) | 100 % outside injected faults |"),
        (f"| Read-back mismatches | {rb['readback_mismatch']}: {STATE_FOR_REPORT.get('scenario_mismatches', 0)} in "
         f"the write-failure scenario (silent write loss injected), "
         f"{rb['readback_mismatch'] - STATE_FOR_REPORT.get('scenario_mismatches', 0)} in the soak | "
         "0 without an injected fault; each escalated |"),
        (f"| Housekeeping SLA compliance ({sla['sla_minutes']:.0f} min) | {sla['within_sla']}/{sla['completed']} "
         f"({_fmt(sla['compliance_pct'], ' %')}) | ≥ 95 % |"),
        (f"| Open exceptions at end of run | {kpis['open_exceptions']} | each in a role's queue "
         "(assigned_role is NOT NULL) |"),
        "",
        "Escalations by reason (each went to the staff exception queue):",
        "",
        "| Reason | Cases |",
        "|---|---|",
        *[f"| `{k}` | {v} |" for k, v in esc.most_common()],
        "",
        "### Timing (simulated, not a baseline)",
        "",
        "In-process runs use a fake clock: human steps (cleaning, inspection) take seconds, not minutes.",
        "The values below only prove the pipeline computes these KPIs. The real baseline comes from",
        "the first weeks of a pilot (Control Center → KPIs, or `GET /kpis?window_hours=168`).",
        "",
        "| Median (minutes) | Value |",
        "|---|---|",
        *[f"| {k.replace('_', ' ')} | {_fmt(v)} |" for k, v in m.items()],
        "",
    ]
    if soak:
        lines += [
            "## Soak (randomized duplicates and out-of-order delivery)",
            "",
            "| Seed | Turnovers | Deliveries | Duplicates | Planned (pass/fail/missing) | Verified | Max WOs per bed | Violations |",
            "|---|---|---|---|---|---|---|---|",
            *[f"| {s['seed']} | {s['beds']} | {s['events_delivered']} | {s['duplicates']} | "
              f"{s['plan'].get('pass', 0)}/{s['plan'].get('fail', 0)}/{s['plan'].get('missing', 0)} | "
              f"{s['outcomes'].get('verified:-', 0)} | {s['max_work_orders_per_bed']} | {len(s['violations'])} |"
              for s in soak],
            "",
        ]
    (out_dir / "kpi-baseline.md").write_text("\n".join(lines))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--live", action="store_true", help="run against a running stack instead of in-process")
    ap.add_argument("--backend", default="http://localhost:8000")
    ap.add_argument("--mock", default="http://localhost:8100")
    ap.add_argument("--log-files", nargs="*", default=[],
                    help="live mode: service log files to scan (e.g. .demo/*.log from make demo-local)")
    ap.add_argument("--soak-seeds", default="7,11,2026", help="in-process soak seeds ('' to skip)")
    ap.add_argument("--out", default=str(ROOT / "reports"))
    args = ap.parse_args()

    stack = LiveStack(args.backend, args.mock, args.log_files) if args.live else InProcessStack()
    print(f"HealthFlow demo gate ({stack.mode})\n\nScenarios:")
    with stack:
        results = run_scenarios(stack)
        checks = evaluate(stack, results)  # before the soak adds cases on the same beds
        seeds = [int(s) for s in args.soak_seeds.split(",") if s.strip()]
        soak = stack.soak(seeds) if seeds else []
        checks.append(soak_check(soak))
        checks.append(log_check(stack.log_lines()))
        # KPI baseline over everything: scenarios + soak (a larger sample for the rates).
        auth = _signed_in(stack)
        kpis = stack.http.get(f"{stack.backend}/kpis", headers=auth).json()
    write_reports(Path(args.out), stack.mode, results, checks, kpis, soak)

    print("\nGates:")
    for c in checks:
        print(f"  {({True: 'PASS', False: 'FAIL', None: 'n/a '})[c.passed]}  {c.rule}\n        {c.detail}")
    ok = all(c.passed is not False for c in checks)
    print(f"\n{'GATE PASSED' if ok else 'GATE FAILED'}. Reports: {args.out}/kpi-baseline.md, {args.out}/demo-gate.json")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
