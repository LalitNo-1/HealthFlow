"""Kill switch / queue-pause flags (persisted, so they survive restarts and apply to all replicas).

Semantics:
* kill_switch  - NO external actions may be executed. Checked by the policy gateway before
                 every write (Phase 2). Events are still ingested and stored, never dropped.
* queue_paused - the agent loop stops consuming new events. Ingest still accepts them.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.audit import record_audit
from app.config import get_settings
from app.models import KILL_SWITCH, KNOWN_FLAGS, QUEUE_PAUSED, SystemFlag


def ensure_default_flags(session: Session) -> None:
    defaults = {KILL_SWITCH: get_settings().kill_switch_default, QUEUE_PAUSED: False}
    for key, enabled in defaults.items():
        if session.get(SystemFlag, key) is None:
            session.add(SystemFlag(key=key, enabled=enabled, updated_by="system:bootstrap"))
    session.commit()


def get_flag(session: Session, key: str) -> bool:
    flag = session.get(SystemFlag, key)
    # Fail SAFE: an unknown/missing kill switch is treated as ON.
    if flag is None:
        return key == KILL_SWITCH
    return flag.enabled


def set_flag(session: Session, key: str, enabled: bool, *, updated_by: str, reason: str | None) -> SystemFlag:
    if key not in KNOWN_FLAGS:
        raise KeyError(key)
    flag = session.get(SystemFlag, key)
    if flag is None:
        flag = SystemFlag(key=key)
        session.add(flag)
    previous = flag.enabled
    flag.enabled = enabled
    flag.reason = reason
    flag.updated_by = updated_by
    record_audit(
        session,
        actor=updated_by,
        action=f"flag.{key}.set",
        outcome="succeeded",
        details={"previous": previous, "enabled": enabled, "reason": reason},
    )
    session.commit()
    return flag


def actions_halted(session: Session) -> bool:
    return get_flag(session, KILL_SWITCH)


def queue_paused(session: Session) -> bool:
    return get_flag(session, QUEUE_PAUSED) or get_flag(session, KILL_SWITCH)
