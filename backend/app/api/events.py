"""POST /events (ingest). Dead-letter review lives in app/api/ops.py (signed-in, /dead-letters)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth import require_event_publisher
from app.config import get_settings
from app.db import get_session
from app.ingest import ingest_event

router = APIRouter(prefix="/events", tags=["events"])
SessionDep = Annotated[Session, Depends(get_session)]


class IngestResponse(BaseModel):
    status: str
    event_id: str | None
    correlation_id: str | None
    reason_code: str | None = None
    issues: list[dict[str, Any]] = []
    dead_letter_id: int | None = None


@router.post(
    "",
    response_model=IngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={422: {"model": IngestResponse}, 409: {"model": IngestResponse}},
    dependencies=[Depends(require_event_publisher)],
)
async def post_event(request: Request, session: SessionDep) -> Any:
    body = await request.body()
    if len(body) > get_settings().max_event_bytes:
        raise HTTPException(status_code=413, detail="event too large")
    outcome = ingest_event(session, body)
    payload = IngestResponse(**outcome.__dict__).model_dump()
    if outcome.status == "dead_lettered":
        code = 409 if outcome.reason_code == "EVENT_ID_CONFLICT" else 422
        return JSONResponse(status_code=code, content=payload)
    return payload
