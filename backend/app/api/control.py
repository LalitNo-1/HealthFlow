"""Operational controls: kill switch / queue pause, audit-chain check.

Reading needs any signed-in user; changing a flag needs bed_manager or ops_admin. The actor
recorded in the audit log is the signed-in user, never a value from the request body.
"""

from __future__ import annotations

from typing import Annotated

from careflow_common.domain import STAFF_ID_PATTERN
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import verify_chain
from app.auth import CONTROL_ROLES, CurrentUser, User, require_roles
from app.db import get_session
from app.flags import set_flag
from app.models import KNOWN_FLAGS, SystemFlag

router = APIRouter(prefix="/control", tags=["control"])
SessionDep = Annotated[Session, Depends(get_session)]


class FlagOut(BaseModel):
    key: str
    enabled: bool
    reason: str | None
    updated_by: str


class FlagUpdate(BaseModel):
    enabled: bool
    reason: str | None = Field(default=None, max_length=200)
    # Deprecated: ignored. The actor is taken from the bearer token.
    updated_by: str | None = Field(default=None, pattern=STAFF_ID_PATTERN)


@router.get("/flags", response_model=list[FlagOut])
def list_flags(session: SessionDep, _: CurrentUser) -> list[FlagOut]:
    rows = session.execute(select(SystemFlag).order_by(SystemFlag.key)).scalars()
    return [FlagOut(key=f.key, enabled=f.enabled, reason=f.reason, updated_by=f.updated_by) for f in rows]


@router.put("/flags/{key}", response_model=FlagOut)
def update_flag(
    key: str, body: FlagUpdate, session: SessionDep, user: Annotated[User, Depends(require_roles(*CONTROL_ROLES))]
) -> FlagOut:
    if key not in KNOWN_FLAGS:
        raise HTTPException(status_code=404, detail=f"unknown flag; known: {list(KNOWN_FLAGS)}")
    f = set_flag(session, key, body.enabled, updated_by=user.actor, reason=body.reason)
    return FlagOut(key=f.key, enabled=f.enabled, reason=f.reason, updated_by=f.updated_by)


@router.get("/audit/verify")
def audit_verify(session: SessionDep, _: CurrentUser) -> dict:
    ok, bad_id = verify_chain(session)
    return {"chain_ok": ok, "first_bad_entry_id": bad_id}
