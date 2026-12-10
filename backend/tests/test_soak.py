"""Randomized duplicate / out-of-order soak across every seeded bed (see tests/soak.py)."""

import pytest

from tests.soak import run_soak


@pytest.mark.parametrize("seed", [7, 11, 2026])
def test_soak_holds_every_hard_rule_and_converges(make_harness, seed):
    h = make_harness(inspection_timeout_seconds=600)
    report = run_soak(h, seed=seed)
    print(report.summary())
    assert report.ok, report.violations
    assert report.beds >= 20 and report.duplicates > 0 and report.ready_writes > 0


def test_soak_checks_catch_a_planted_false_ready_write(make_harness):
    """Guards against vacuous checks: a rogue 'ready' write straight to Bed Management (no
    inspection, bypassing HealthFlow) must be reported."""
    from tests.soak import SoakReport, check

    h = make_harness(inspection_timeout_seconds=600)
    report = run_soak(h, seed=7)
    assert report.ok
    bed = next(b for b, kind in report.bed_plan.items() if kind == "missing")
    r = h.mock.put(f"/beds/{bed}/status", headers={"Idempotency-Key": "rogue-write-0001"},
                   json={"status": "ready", "actor": "rogue-script"})
    assert r.status_code == 200
    recheck = SoakReport(seed=7, bed_plan=report.bed_plan)
    check(h, recheck)
    assert any(bed in v and "without a prior passed inspection" in v for v in recheck.violations)
    assert any(bed in v and "planned missing" in v for v in recheck.violations)
