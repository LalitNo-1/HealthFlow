"""careflow-sim CLI.

  careflow-sim list
  careflow-sim run happy_path [--dry-run] [--record out.jsonl]
  careflow-sim run all
  careflow-sim emit vacancy_confirmed --bed SYN-BED-3A-01 [--source bed_management] [--notes "..."]
  careflow-sim generate --count 50 --seed 7 --failure-rate 0.2 --out stream.jsonl
  careflow-sim replay stream.jsonl [--delay 0.1]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from careflow_common.events import EventType, build_event

from mock_systems.seed import build_seed
from mock_systems.sim.generator import generate_stream
from mock_systems.sim.runner import Runner
from mock_systems.sim.scenarios import SCENARIOS

DEFAULT_BACKEND = os.environ.get("CAREFLOW_BACKEND_URL", "http://localhost:8000")
DEFAULT_MOCK = os.environ.get("CAREFLOW_MOCK_URL", "http://localhost:8100")


def _write_jsonl(path: str, events: list[dict]) -> None:
    with Path(path).open("w") as f:
        f.writelines(json.dumps(ev) + "\n" for ev in events)


def _read_jsonl(path: str) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def cmd_list(_: argparse.Namespace) -> int:
    print(f"{'scenario':28} {'accept.':8} {'bed':16} title")
    for s in SCENARIOS.values():
        print(f"{s.name:28} {s.acceptance or '-':8} {s.bed_id:16} {s.title}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    names = list(SCENARIOS) if args.scenario == "all" else [args.scenario]
    unknown = [n for n in names if n not in SCENARIOS]
    if unknown:
        print(f"unknown scenario(s): {unknown}. Try `careflow-sim list`.", file=sys.stderr)
        return 2
    runner = Runner(args.backend, args.mock, dry_run=args.dry_run, timeout_s=args.timeout)
    all_ok = True
    recorded: list[dict] = []
    for name in names:
        sc = SCENARIOS[name]
        print(f"\n=== {sc.name}: {sc.title}")
        print(f"    expected: {sc.expected}")
        report = runner.run(sc, reset_mocks=not args.no_reset)
        for r in report.results:
            print(f"  [{r.status:4}] {r.index:2}. {r.op:20} {r.detail}")
        print(f"  => {'OK' if report.ok else 'FAILED'}  (correlation_id={report.correlation_id})")
        all_ok &= report.ok
        recorded.extend(report.events)
    if args.record:
        _write_jsonl(args.record, recorded)
        print(f"\nrecorded {len(recorded)} events to {args.record}")
    return 0 if all_ok else 1


def cmd_emit(args: argparse.Namespace) -> int:
    seed = build_seed()
    bed = seed.beds.get(args.bed)
    if bed is None:
        print(f"unknown bed {args.bed}", file=sys.stderr)
        return 2
    et = EventType(args.event_type)
    payload: dict = {"bed_id": bed.bed_id}
    if et in (EventType.DISCHARGE_CONFIRMED, EventType.VACANCY_CONFIRMED):
        payload["ward"] = bed.ward
        enc = args.encounter or bed.current_encounter_id
        if enc:
            payload["encounter_id"] = enc
        elif et == EventType.DISCHARGE_CONFIRMED:
            print("discharge_confirmed needs --encounter (bed has none in seed)", file=sys.stderr)
            return 2
    if et in (EventType.CLEANING_COMPLETED, EventType.INSPECTION_SIGNED_OFF, EventType.INSPECTION_FAILED):
        if not args.work_order:
            print(f"{et.value} needs --work-order", file=sys.stderr)
            return 2
        payload["work_order_id"] = args.work_order
        staff = args.staff or "SYN-STAFF-104"
        if et == EventType.CLEANING_COMPLETED:
            payload |= {"cleaning_category": bed.required_cleaning.value, "completed_by": staff}
        elif et == EventType.INSPECTION_SIGNED_OFF:
            payload |= {"inspector_id": staff, "checklist_passed": True}
        else:
            payload |= {"inspector_id": staff, "failure_reasons": ["manual fail"]}
    if args.notes:
        payload["notes"] = args.notes
    ev = build_event(et, payload, source=args.source)
    if args.dry_run:
        print(json.dumps(ev, indent=2))
        return 0
    runner = Runner(args.backend, args.mock)
    code = runner.replay([ev])[0][1]
    print(f"{ev['event_id']} -> HTTP {code}")
    return 0 if code < 400 else 1


def cmd_generate(args: argparse.Namespace) -> int:
    events = generate_stream(args.count, seed=args.seed, failure_rate=args.failure_rate)
    if args.out:
        _write_jsonl(args.out, events)
        print(f"wrote {len(events)} events for {args.count} turnovers to {args.out}")
    else:
        for ev in events:
            print(json.dumps(ev))
    return 0


def cmd_replay(args: argparse.Namespace) -> int:
    events = _read_jsonl(args.file)
    runner = Runner(args.backend, args.mock)
    counts: dict[int, int] = {}
    for _, code in runner.replay(events, delay_s=args.delay):
        counts[code] = counts.get(code, 0) + 1
    print(f"replayed {len(events)} events; HTTP status counts: {dict(sorted(counts.items()))}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="careflow-sim", description="CareFlow synthetic event generator / replayer")
    p.add_argument("--backend", default=DEFAULT_BACKEND, help="HealthFlow backend base URL")
    p.add_argument("--mock", default=DEFAULT_MOCK, help="mock systems base URL")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="list scenarios").set_defaults(fn=cmd_list)

    r = sub.add_parser("run", help="run a scenario (or 'all') against the live stack")
    r.add_argument("scenario")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--no-reset", action="store_true", help="do not reset mock state first")
    r.add_argument("--timeout", type=float, default=20.0)
    r.add_argument("--record", help="write emitted events to a JSONL file")
    r.set_defaults(fn=cmd_run)

    e = sub.add_parser("emit", help="emit a single ad-hoc event")
    e.add_argument("event_type", choices=[t.value for t in EventType])
    e.add_argument("--bed", required=True)
    e.add_argument("--encounter")
    e.add_argument("--work-order")
    e.add_argument("--staff")
    e.add_argument("--source", help="override source (to test authority checks)")
    e.add_argument("--notes")
    e.add_argument("--dry-run", action="store_true")
    e.set_defaults(fn=cmd_emit)

    g = sub.add_parser("generate", help="generate a deterministic synthetic event stream")
    g.add_argument("--count", type=int, default=20)
    g.add_argument("--seed", type=int, default=7)
    g.add_argument("--failure-rate", type=float, default=0.2)
    g.add_argument("--out")
    g.set_defaults(fn=cmd_generate)

    rp = sub.add_parser("replay", help="replay a JSONL event file to the backend (event_ids preserved)")
    rp.add_argument("file")
    rp.add_argument("--delay", type=float, default=0.0)
    rp.set_defaults(fn=cmd_replay)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
