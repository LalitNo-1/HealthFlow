from fastapi.testclient import TestClient
from mock_systems.main import app
from mock_systems.routers import scenarios


def test_list_and_single_active_run(monkeypatch):
    import threading

    gate = threading.Event()

    class SlowRunner:
        def run(self, sc, on_step=None):
            gate.wait(5)
            from mock_systems.sim.runner import RunReport

            return RunReport(scenario=sc.name, correlation_id="corr-test-0001")

    monkeypatch.setattr(scenarios, "make_runner", SlowRunner)
    c = TestClient(app)
    assert any(s["name"] == "happy_path" for s in c.get("/admin/scenarios").json())
    run = c.post("/admin/scenarios/happy_path/run").json()
    assert c.post("/admin/scenarios/kill_switch/run").status_code == 409  # scenarios reset the mocks
    gate.set()
    for _ in range(100):
        if c.get(f"/admin/scenarios/runs/{run['run_id']}").json()["status"] != "running":
            break
        threading.Event().wait(0.02)
    assert c.get(f"/admin/scenarios/runs/{run['run_id']}").json()["status"] == "passed"
    assert c.post("/admin/scenarios/nope/run").status_code == 404
