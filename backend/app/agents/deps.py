"""Dependencies injected into every agent node (no globals, fully testable)."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from app.clock import Clock
from app.config import Settings
from app.gateway import PolicyGateway
from app.llm import LLMClient
from app.tools import HospitalSystemsClient


@dataclass
class Deps:
    session_factory: sessionmaker[Session]
    tools: HospitalSystemsClient  # agents use READ methods directly; writes only via gateway
    llm: LLMClient
    settings: Settings
    clock: Clock
    gateway: PolicyGateway

    @classmethod
    def build(
        cls,
        session_factory: sessionmaker[Session],
        tools: HospitalSystemsClient,
        llm: LLMClient,
        settings: Settings,
        clock: Clock | None = None,
    ) -> Deps:
        clock = clock or Clock()
        return cls(session_factory, tools, llm, settings, clock, PolicyGateway(tools, settings, clock))
