"""Every API route requires authentication unless it is on a short, reviewed allowlist.

Sweeps every operation in the OpenAPI schema, so a new endpoint without auth fails here (that is how the old
unauthenticated GET /events/dead-letters slipped through)."""

import re

from app.main import app

PUBLIC = {
    ("GET", "/health"), ("GET", "/health/ready"),          # probes
    ("GET", "/auth/config"),                               # tells the UI which sign-in to use
    ("GET", "/auth/personas"), ("POST", "/auth/dev-login"),  # dev only: 404 unless auth_mode=dev
    # Machine-to-machine ingest is open in LOCAL dev mode only. In Entra mode it needs the
    # Events.Write app role (test_entra_auth: anonymous and user tokens get 401), and the
    # startup guard refuses dev auth outside local.
    ("POST", "/events"),
}


def concrete(path: str) -> str:
    # Fill path params with syntactically valid values so validation doesn't 422 before auth.
    path = re.sub(r"\{[^}]*id\}", "00000000-0000-0000-0000-000000000001", path)
    return re.sub(r"\{[^}]+\}", "x", path)


def test_every_non_public_route_rejects_anonymous_callers(client, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "demo_mode", True)  # otherwise /demo/* 404s before auth runs
    checked = []
    for path, ops in app.openapi()["paths"].items():
        for method in (m.upper() for m in ops):
            if (method, path) in PUBLIC:
                continue
            r = client.request(method, concrete(path), json={})
            checked.append((method, path))
            assert r.status_code == 401, f"{method} {path} -> {r.status_code} without a token"
    assert ("GET", "/dead-letters") in checked and ("POST", "/dead-letters/{dl_id}/replay") in checked
    assert len(checked) > 15
