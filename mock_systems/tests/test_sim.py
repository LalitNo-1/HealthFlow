from careflow_common.events import IssueCode, validate_event
from mock_systems.sim.cli import main
from mock_systems.sim.generator import generate_stream
from mock_systems.sim.runner import Runner
from mock_systems.sim.scenarios import SCENARIOS

KNOWN_OPS = {
    "discharge", "vacate", "complete_cleaning", "inspect", "emit", "resend",
    "set_faults", "set_flag", "wait", "wait_for_work_order", "expect",
}


def test_all_seven_acceptance_scenarios_defined():
    assert {s.acceptance for s in SCENARIOS.values() if s.acceptance} == {"1", "2", "3", "4", "5", "6", "7"}


def test_scenarios_use_known_ops_and_distinct_beds():
    for s in SCENARIOS.values():
        assert {st.op for st in s.steps} <= KNOWN_OPS, s.name
    beds = [s.bed_id for s in SCENARIOS.values()]
    assert len(beds) == len(set(beds))


def test_all_scenarios_dry_run_cleanly():
    runner = Runner("http://backend.invalid", "http://mock.invalid", dry_run=True)
    for s in SCENARIOS.values():
        report = runner.run(s)
        assert report.ok, (s.name, report.results)


def test_invalid_events_scenario_events_fail_validation_for_the_right_reason():
    runner = Runner("http://backend.invalid", "http://mock.invalid", dry_run=True)
    report = runner.run(SCENARIOS["invalid_events"])
    got = [validate_event(ev) for ev in report.events]
    assert [r.ok for r in got] == [False] * 4
    assert got[0].primary_code == IssueCode.NON_AUTHORITATIVE_SOURCE
    assert IssueCode.NON_SYNTHETIC_DATA in {i.code for i in got[1].issues}
    assert got[2].primary_code == IssueCode.UNSUPPORTED_VERSION


def test_generator_is_deterministic_and_valid():
    a = generate_stream(30, seed=11)
    assert a == generate_stream(30, seed=11)
    assert a != generate_stream(30, seed=12)
    assert all(validate_event(ev).ok for ev in a)


def test_generator_includes_duplicates_when_failures_enabled():
    events = generate_stream(60, seed=3, failure_rate=1.0)
    ids = [e["event_id"] for e in events]
    assert len(ids) > len(set(ids))


def test_cli_list_and_generate(tmp_path, capsys):
    assert main(["list"]) == 0
    out = tmp_path / "s.jsonl"
    assert main(["generate", "--count", "5", "--out", str(out)]) == 0
    assert out.read_text().count("\n") >= 5
