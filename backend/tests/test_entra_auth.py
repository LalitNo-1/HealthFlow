"""Entra ID mode: token validation, app-role mapping, deny-by-default, event publisher tokens.

A locally generated RSA key stands in for the tenant's published signing key."""

import time
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app import auth
from app.config import get_settings

TENANT = "00000000-0000-0000-0000-00000000aaaa"
AUD = "api://careflow-healthflow"
ISS = f"https://login.microsoftonline.com/{TENANT}/v2.0"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class _Key:
    key = KEY.public_key()


class FakeJwks:
    def get_signing_key_from_jwt(self, token):
        if jwt.get_unverified_header(token).get("kid") != "k1":
            raise jwt.PyJWKClientError("unknown kid")
        return _Key()


@pytest.fixture
def entra(monkeypatch):
    s = get_settings()
    for k, v in {"auth_mode": "entra", "entra_tenant_id": TENANT, "entra_api_audience": AUD,
                 "entra_spa_client_id": "spa-client", "entra_api_scope": f"{AUD}/Access"}.items():
        monkeypatch.setattr(s, k, v)
    monkeypatch.setattr(auth, "_jwks_client", lambda url: FakeJwks())


def token(*, roles=("HealthFlow.BedManager",), key=KEY, kid="k1", **over) -> dict:
    now = int(time.time())
    claims = {"aud": AUD, "iss": ISS, "sub": "s", "oid": str(uuid.UUID(int=7)), "name": "Synthetic Entra User",
              "roles": list(roles), "iat": now, "nbf": now, "exp": now + 600} | over
    claims = {k: v for k, v in claims.items() if v is not None}
    t = jwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})
    return {"Authorization": f"Bearer {t}"}


def test_valid_token_maps_app_roles_to_a_user(entra, client):
    me = client.get("/auth/me", headers=token(roles=["HealthFlow.ClinicalStaff", "Unrelated.Role"])).json()
    assert me == {"staff_id": "00000000000000000000000000000007", "display_name": "Synthetic Entra User",
                  "roles": ["clinical_staff"]}


@pytest.mark.parametrize("bad", [
    {"key": OTHER_KEY},                         # forged signature
    {"kid": "nope"},                            # key not published by the tenant
    {"aud": "api://someone-else"},              # token for another API
    {"iss": "https://evil.example/v2.0"},       # wrong issuer / tenant
    {"exp": int(time.time()) - 3600},           # expired (beyond leeway)
    {"nbf": int(time.time()) + 3600},           # not yet valid
    {"roles": []},                              # signed in but no app role => no access
    {"oid": None},                              # no object id
    {"idtyp": "app"},                           # app-only token can't use the Control Center
])
def test_invalid_tokens_are_rejected(entra, client, bad):
    assert client.get("/cases", headers=token(**bad)).status_code == 401


def test_hs256_and_none_algorithms_are_refused(entra, client):
    now = int(time.time())
    claims = {"aud": AUD, "iss": ISS, "sub": "s", "oid": str(uuid.UUID(int=7)), "roles": ["HealthFlow.OpsAdmin"],
              "iat": now, "exp": now + 600}
    for t in (jwt.encode(claims, "secret", algorithm="HS256", headers={"kid": "k1"}),
              jwt.encode(claims, None, algorithm="none", headers={"kid": "k1"})):
        assert client.get("/cases", headers={"Authorization": f"Bearer {t}"}).status_code == 401


def test_role_enforcement_and_audit_actor_in_entra_mode(entra, client):
    assert client.put("/control/flags/kill_switch", json={"enabled": True},
                      headers=token(roles=["HealthFlow.Viewer"])).status_code == 403
    r = client.put("/control/flags/kill_switch", json={"enabled": True, "reason": "drill"},
                   headers=token(roles=["HealthFlow.OpsAdmin"]))
    assert r.status_code == 200 and r.json()["updated_by"] == "staff:00000000000000000000000000000007"


def test_dev_login_is_disabled_and_dev_tokens_rejected_in_entra_mode(entra, client):
    dev_token, _ = auth.issue_token(auth.PERSONAS["SYN-STAFF-904"])
    assert client.post("/auth/dev-login", json={"staff_id": "SYN-STAFF-904"}).status_code == 404
    assert client.get("/auth/personas").json() == []
    assert client.get("/cases", headers={"Authorization": f"Bearer {dev_token}"}).status_code == 401
    cfg = client.get("/auth/config").json()
    assert cfg == {"mode": "entra", "authority": f"https://login.microsoftonline.com/{TENANT}",
                   "client_id": "spa-client", "scopes": [f"{AUD}/Access"]}


def test_event_ingest_requires_publisher_app_role_in_entra_mode(entra, client):
    from careflow_common.events import EventType, build_event

    ev = build_event(EventType.VACANCY_CONFIRMED, {"bed_id": "SYN-BED-3A-01", "ward": "SYN-WARD-3A"})
    assert client.post("/events", json=ev).status_code == 401
    user = token(roles=["HealthFlow.BedManager"])
    assert client.post("/events", json=ev, headers=user).status_code == 401
    publisher = token(roles=["HealthFlow.Events.Write"], idtyp="app")
    assert client.post("/events", json=ev, headers=publisher).status_code == 202


def test_misconfigured_entra_denies_everything(entra, client, monkeypatch):
    monkeypatch.setattr(get_settings(), "entra_api_audience", "")
    assert client.get("/auth/me", headers=token()).status_code == 401
