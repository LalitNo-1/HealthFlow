import pytest
from fastapi.testclient import TestClient
from mock_systems.main import app
from mock_systems.state import STATE


@pytest.fixture
def client():
    STATE.reset()
    with TestClient(app) as c:
        yield c
    STATE.reset()
