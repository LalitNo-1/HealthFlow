"""Production guardrails, passwordless Postgres, connector managed-identity auth."""

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import PG_ENTRA_SCOPE, make_engine
from app.hardening import UnsafeConfiguration, enforce, production_problems
from app.tools.auth import connector_auth

PROD_OK = {
    "environment": "prod", "auth_mode": "entra", "entra_tenant_id": "t", "entra_api_audience": "api://x",
    "database_url": "postgresql+psycopg://id-careflow@pg.postgres.database.azure.com/careflow",
    "database_entra_auth": True, "queue_backend": "servicebus",
    "servicebus_fully_qualified_namespace": "sb.servicebus.windows.net",
    "mock_base_url": "https://integration.example.org", "llm_provider": "azure",
}
AOAI = {"AZURE_OPENAI_ENDPOINT": "https://aoai", "AZURE_OPENAI_DEPLOYMENT": "gpt"}


def test_local_is_unrestricted():
    assert production_problems(Settings(_env_file=None), env={}) == []


def test_fully_configured_prod_passes():
    assert production_problems(Settings(_env_file=None, **PROD_OK), env=AOAI) == []


def test_prod_with_local_defaults_lists_every_problem():
    probs = production_problems(Settings(_env_file=None, environment="prod", demo_mode=True, dev_auth_secret="x"),
                                env={"AZURE_OPENAI_API_KEY": "k"})
    text = " ".join(probs)
    for needle in ("auth_mode", "demo_mode", "dev_auth_secret", "PostgreSQL", "database_entra_auth",
                   "servicebus", "https", "AZURE_OPENAI_API_KEY"):
        assert needle in text, needle


@pytest.mark.parametrize("override", [
    {"database_url": "postgresql+psycopg://u:hunter2@pg/careflow"},   # stored password
    {"auth_mode": "dev"},
    {"checkpoint_backend": "sqlite"},
    {"demo_mode": True},
])
def test_single_regressions_are_caught(override):
    assert production_problems(Settings(_env_file=None, **(PROD_OK | override)), env=AOAI)


def test_backend_refuses_to_start_when_unsafe(engine, monkeypatch):
    from app.config import get_settings
    from app.main import app

    monkeypatch.setattr(get_settings(), "environment", "prod")
    with pytest.raises(UnsafeConfiguration), TestClient(app):
        pass
    with pytest.raises(UnsafeConfiguration):
        enforce(get_settings(), env={})


class FakeCredential:
    def __init__(self):
        self.scopes = []

    def get_token(self, scope):
        self.scopes.append(scope)
        return type("T", (), {"token": f"tok-{len(self.scopes)}"})()


def test_postgres_connections_use_a_fresh_entra_token_each():
    cred = FakeCredential()
    eng = make_engine("postgresql+psycopg://id-careflow@pg.example/careflow", entra_auth=True, credential=cred)
    seen = []
    for _ in range(2):
        cparams: dict = {}
        for fn in eng.dialect.dispatch.do_connect:
            fn(eng.dialect, None, [], cparams)
        seen.append(cparams)
    assert [c["password"] for c in seen] == ["tok-1", "tok-2"] and seen[0]["sslmode"] == "require"
    assert cred.scopes == [PG_ENTRA_SCOPE] * 2


def test_connector_calls_carry_managed_identity_token():
    assert connector_auth(Settings(_env_file=None)) is None
    cred = FakeCredential()
    auth = connector_auth(Settings(_env_file=None, hospital_api_scope="api://hospital/.default"), credential=cred)
    seen = {}

    def handler(req):
        seen["auth"] = req.headers.get("authorization")
        return httpx.Response(200, json={})

    httpx.Client(transport=httpx.MockTransport(handler), auth=auth).get("https://hospital.example/beds")
    assert seen["auth"] == "Bearer tok-1" and cred.scopes == ["api://hospital/.default"]


def test_runtime_db_grants_are_least_privilege_and_injection_safe():
    from app.setup_db import grant_statements

    sql = grant_statements("id-careflow-prod-app", "careflow")
    assert 'REVOKE UPDATE, DELETE, TRUNCATE ON audit_log FROM "id-careflow-prod-app"' in sql
    assert 'REVOKE CREATE ON SCHEMA public FROM "id-careflow-prod-app"' in sql
    assert not any("ALL PRIVILEGES" in s or "SUPERUSER" in s for s in sql)
    for bad in ('x"; DROP TABLE cases; --', "a b", ""):
        with pytest.raises(ValueError):
            grant_statements(bad, "careflow")
