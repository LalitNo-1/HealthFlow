"""Dev sign-in for synthetic personas (local only; Entra ID replaces this in Phase 4)."""

from __future__ import annotations

from careflow_common.domain import STAFF_ID_PATTERN
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.auth import PERSONAS, CurrentUser, issue_token
from app.config import get_settings

router = APIRouter(prefix="/auth", tags=["auth"])


class DevLogin(BaseModel):
    staff_id: str = Field(pattern=STAFF_ID_PATTERN)


@router.get("/config")
def auth_config() -> dict:
    """Public: tells the Control Center how to sign in. Contains no secrets."""
    s = get_settings()
    if s.auth_mode == "entra":
        return {"mode": "entra", "authority": f"{s.entra_authority_host.rstrip('/')}/{s.entra_tenant_id}",
                "client_id": s.entra_spa_client_id, "scopes": [s.entra_api_scope] if s.entra_api_scope else []}
    return {"mode": "dev"}


@router.get("/personas")
def personas() -> list[dict]:
    if get_settings().auth_mode != "dev":
        return []
    return [{"staff_id": p.staff_id, "display_name": p.display_name, "roles": list(p.roles)} for p in PERSONAS.values()]


@router.post("/dev-login")
def dev_login(body: DevLogin) -> dict:
    if get_settings().auth_mode != "dev":
        raise HTTPException(404, "dev login is disabled")
    persona = PERSONAS.get(body.staff_id)
    if persona is None:
        raise HTTPException(401, "unknown persona")
    token, exp = issue_token(persona)
    return {"access_token": token, "token_type": "bearer", "expires_at": exp,
            "user": {"staff_id": persona.staff_id, "display_name": persona.display_name, "roles": list(persona.roles)}}


@router.get("/me")
def me(user: CurrentUser) -> dict:
    return user.to_dict()
