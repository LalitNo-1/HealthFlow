"""End-to-end: every `careflow-sim` scenario, run by the real CLI runner, against
mock systems -> (emitted events) -> backend /events -> worker/LangGraph -> mock writes.

All in-process: the runner's HTTP goes to TestClients, mock emission goes to the backend
ASGI app, and the runner's `pump` hook drives the worker and advances a fake clock.
"""

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

mock_main = pytest.importorskip("mock_systems.main")
from mock_systems import common as mock_common
from mock_systems.sim.runner import Runner
from mock_systems.sim.scenarios import SCENARIOS

from app.models import DeadLetter, InboundEvent


class HostRouter(httpx.BaseTransport):
    def __init__(self, routes: dict[str, TestClient]):
        self.routes = routes

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        # Go through TestClient's public API (its internals may be httpx or httpx2).
        tc = self.routes[request.url.host]
        path = request.url.raw_path.decode()
        r = tc.request(request.method, path, content=request.read(), headers=dict(request.headers))
        return httpx.Response(r.status_code, headers=list(r.headers.items()), content=r.content)


@pytest.fixture
def stack(client, make_harness):
    from app.main import app as backend_app

    h = make_harness(inspection_timeout_seconds=30)
    mock_common.EMIT_TRANSPORT = httpx.ASGITransport(app=backend_app)

    def pump():
        h.clock.advance(5)
        h.worker.run_once()

    http = httpx.Client(transport=HostRouter({"backend": client, "mock": h.mock}))
    runner = Runner("http://backend", "http://mock", client=http, timeout_s=5, poll_s=0.0, pump=pump)
    yield h, runner
    mock_common.EMIT_TRANSPORT = None


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_scenario_passes_end_to_end(stack, name):
    _, runner = stack
    report = runner.run(SCENARIOS[name])
    assert report.ok, "\n".join(f"{r.index} {r.op} {r.status} {r.detail}" for r in report.results)


def test_all_scenarios_back_to_back_on_one_backend(stack):
    _, runner = stack
    for sc in SCENARIOS.values():
        report = runner.run(sc)
        assert report.ok, (sc.name, [(r.op, r.status, r.detail) for r in report.results if r.status != "PASS"])


def test_invalid_events_are_dead_lettered_with_precise_codes(stack, session):
    _, runner = stack
    runner.run(SCENARIOS["invalid_events"])
    assert session.execute(select(InboundEvent)).first() is None
    codes = sorted(d.reason_code for d in session.execute(select(DeadLetter)).scalars())
    assert codes == sorted(["NON_AUTHORITATIVE_SOURCE", "NON_SYNTHETIC_DATA", "UNSUPPORTED_VERSION", "SCHEMA_INVALID"])
