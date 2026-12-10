"""Control Center authentication and role-scoped authorization.

Two modes behind one `current_user` dependency (routes never change):

* "dev" (local only): a fixed set of synthetic personas and HMAC-signed bearer tokens.
* "entra" (Azure): Microsoft Entra ID access tokens (RS256 JWT) validated against the tenant's
  published signing keys, with audience, issuer, expiry and not-before checks. Roles come from
  the API app registration's *app roles* (see APP_ROLE_MAP), assigned to users/groups in Entra.
  Event publishers (hospital integration services) use app-only tokens with `Events.Write`.

Roles (least privilege):
  bed_manager              read all; act on bed_manager exceptions; kill switch / queue pause; demo replay
  housekeeping_supervisor  read all; act on housekeeping_supervisor exceptions
  clinical_staff           read all; act on clinical_staff exceptions (clinical requests)
  ops_admin                read all; kill switch / queue pause; demo replay. NOT exception resolution
  viewer                   read only

Nobody can approve an inspection sign-off from the Control Center: sign-off evidence must come
from the Staff Portal (the authoritative source). That rule lives in the policy gateway.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, HTTPException, Request

from app.config import get_settings


class Role(StrEnum):
    BED_MANAGER = "bed_manager"
    HOUSEKEEPING_SUPERVISOR = "housekeeping_supervisor"
    CLINICAL_STAFF = "clinical_staff"
    OPS_ADMIN = "ops_admin"
    VIEWER = "viewer"


# Roles whose members may act on exceptions assigned to that same role.
EXCEPTION_ROLES = frozenset({Role.BED_MANAGER, Role.HOUSEKEEPING_SUPERVISOR, Role.CLINICAL_STAFF})
CONTROL_ROLES = frozenset({Role.BED_MANAGER, Role.OPS_ADMIN})


@dataclass(frozen=True)
class Persona:
    staff_id: str
    display_name: str
    roles: tuple[Role, ...]


# Synthetic personas only. Staff IDs are in a range the mock rosters never use (9xx).
PERSONAS: dict[str, Persona] = {
    p.staff_id: p
    for p in (
        Persona("SYN-STAFF-901", "Demo Bed Manager", (Role.BED_MANAGER,)),
        Persona("SYN-STAFF-902", "Demo Housekeeping Supervisor", (Role.HOUSEKEEPING_SUPERVISOR,)),
        Persona("SYN-STAFF-903", "Demo Clinical Staff", (Role.CLINICAL_STAFF,)),
        Persona("SYN-STAFF-904", "Demo Ops Admin", (Role.OPS_ADMIN,)),
        Persona("SYN-STAFF-905", "Demo Viewer", (Role.VIEWER,)),
    )
}


@dataclass(frozen=True)
class User:
    staff_id: str
    display_name: str
    roles: frozenset[Role]

    @property
    def actor(self) -> str:
        return f"staff:{self.staff_id}"

    def has_any(self, roles: frozenset[Role] | set[Role]) -> bool:
        return bool(self.roles & set(roles))

    def to_dict(self) -> dict:
        return {"staff_id": self.staff_id, "display_name": self.display_name, "roles": sorted(self.roles)}


# --- tokens -----------------------------------------------------------------------------

def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


@lru_cache(maxsize=1)
def _random_secret() -> bytes:
    return secrets.token_bytes(32)


def _secret() -> bytes:
    configured = get_settings().dev_auth_secret
    return configured.encode() if configured else _random_secret()


def issue_token(persona: Persona, *, now: float | None = None) -> tuple[str, int]:
    exp = int((time.time() if now is None else now) + get_settings().token_ttl_seconds)
    body = _b64(json.dumps({"sub": persona.staff_id, "exp": exp}, separators=(",", ":")).encode())
    sig = _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}", exp


def verify_token(token: str, *, now: float | None = None) -> User | None:
    try:
        body, sig = token.split(".", 1)
        expected = _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        claims = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(claims, dict) or claims.get("exp", 0) < (time.time() if now is None else now):
        return None
    # Roles come from the server-side persona table, never from the token.
    persona = PERSONAS.get(claims.get("sub", ""))
    if persona is None:
        return None
    return User(persona.staff_id, persona.display_name, frozenset(persona.roles))


# --- FastAPI dependencies ---------------------------------------------------------------

# --- Entra ID -----------------------------------------------------------------------------

# App role *values* defined on the API app registration (infra/entra/app-roles.json).
APP_ROLE_MAP: dict[str, Role] = {
    "HealthFlow.BedManager": Role.BED_MANAGER,
    "HealthFlow.HousekeepingSupervisor": Role.HOUSEKEEPING_SUPERVISOR,
    "HealthFlow.ClinicalStaff": Role.CLINICAL_STAFF,
    "HealthFlow.OpsAdmin": Role.OPS_ADMIN,
    "HealthFlow.Viewer": Role.VIEWER,
}
EVENTS_WRITE_ROLE = "HealthFlow.Events.Write"


@lru_cache(maxsize=4)
def _jwks_client(url: str):
    import jwt  # PyJWT[crypto]; only needed in entra mode

    return jwt.PyJWKClient(url, cache_keys=True, lifespan=3600)


def _entra_endpoints() -> tuple[str, str]:
    s = get_settings()
    host = s.entra_authority_host.rstrip("/")
    issuer = f"{host}/{s.entra_tenant_id}/v2.0"
    jwks = s.entra_jwks_url or f"{host}/{s.entra_tenant_id}/discovery/v2.0/keys"
    return issuer, jwks


def verify_entra_token(token: str) -> dict | None:
    """Validate an Entra access token; return its claims or None. Never raises on bad input."""
    import jwt

    s = get_settings()
    if not (s.entra_tenant_id and s.entra_api_audience):
        return None  # misconfigured => deny
    issuer, jwks = _entra_endpoints()
    try:
        key = _jwks_client(jwks).get_signing_key_from_jwt(token).key
        return jwt.decode(
            token, key, algorithms=["RS256"], audience=s.entra_api_audience, issuer=issuer,
            options={"require": ["exp", "iat", "aud", "iss", "sub"]}, leeway=60,
        )
    except jwt.PyJWTError:
        return None


def _user_from_entra(claims: dict) -> User | None:
    if claims.get("idtyp") == "app":
        return None  # app-only tokens are for event publishers, not the Control Center
    oid = str(claims.get("oid", "")).replace("-", "")
    roles = frozenset(APP_ROLE_MAP[r] for r in claims.get("roles", []) if r in APP_ROLE_MAP)
    if len(oid) != 32 or not roles:
        return None  # no app role assigned => no access (deny by default)
    name = str(claims.get("name") or claims.get("preferred_username") or "Entra user")[:80]
    # staff_id is the object id without dashes (32 chars): stable, non-PII, fits audit columns.
    return User(oid, name, roles)


def _bearer(request: Request) -> str | None:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return token if scheme.lower() == "bearer" and token else None


def current_user(request: Request) -> User:
    token = _bearer(request)
    user = None
    if token:
        if get_settings().auth_mode == "dev":
            user = verify_token(token)
        else:
            claims = verify_entra_token(token)
            user = _user_from_entra(claims) if claims else None
    if user is None:
        raise HTTPException(401, "authentication required", headers={"WWW-Authenticate": "Bearer"})
    return user


def require_event_publisher(request: Request) -> None:
    """POST /events. Local dev: open (bound to localhost / the compose network). Entra: an
    app-only token carrying the Events.Write app role (managed identity of an integration)."""
    if get_settings().auth_mode == "dev":
        return
    token = _bearer(request)
    claims = verify_entra_token(token) if token else None
    if not claims or EVENTS_WRITE_ROLE not in claims.get("roles", []):
        raise HTTPException(401, "event publisher token required", headers={"WWW-Authenticate": "Bearer"})


CurrentUser = Annotated[User, Depends(current_user)]


def require_roles(*roles: Role):
    allowed = frozenset(roles)

    def dep(user: CurrentUser) -> User:
        if not user.has_any(allowed):
            raise HTTPException(403, f"requires one of roles: {sorted(allowed)}")
        return user

    return dep
