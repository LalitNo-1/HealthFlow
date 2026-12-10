from pathlib import Path

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from alembic import command
from app import db
from app.db import make_engine

BACKEND_DIR = Path(__file__).resolve().parents[1]


def alembic_config(url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


@pytest.fixture
def db_url(tmp_path) -> str:
    return f"sqlite+pysqlite:///{tmp_path / 'test.db'}"


@pytest.fixture
def engine(db_url):
    """A fresh database built by the REAL migrations (not metadata.create_all)."""
    command.upgrade(alembic_config(db_url), "head")
    eng = make_engine(db_url)
    db.set_engine(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine):
    with Session(engine, expire_on_commit=False) as s:
        yield s


@pytest.fixture
def client(engine):
    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture
def make_harness(engine, tmp_path):
    from mock_systems.state import set_clock

    from tests.harness import Harness

    def _make(**kw):
        return Harness(engine, tmp_path, **kw)

    yield _make
    set_clock(None)


@pytest.fixture
def h(make_harness):
    return make_harness()


BED_MANAGER, HK_SUPERVISOR, CLINICAL, OPS_ADMIN, VIEWER = (
    "SYN-STAFF-901", "SYN-STAFF-902", "SYN-STAFF-903", "SYN-STAFF-904", "SYN-STAFF-905")


@pytest.fixture
def login(client):
    """login(staff_id) -> Authorization headers for that synthetic persona."""

    def _login(staff_id: str = BED_MANAGER) -> dict[str, str]:
        r = client.post("/auth/dev-login", json={"staff_id": staff_id})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    return _login
