"""Queue abstraction used by the worker.

Implementations:
* DbInboxQueue   - default; the `inbound_events` table IS the queue (transactional inbox).
* InMemoryQueue  - for unit tests / experiments.
* ServiceBusQueue - Azure Service Bus (Phase 4). Same semantics: complete / abandon / dead-letter.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass
class QueueMessage:
    message_id: str
    event_id: str
    envelope: dict[str, Any]
    delivery_count: int


class EventQueue(Protocol):
    def send(self, envelope: dict[str, Any]) -> None: ...

    def receive(self, max_messages: int) -> list[QueueMessage]: ...

    def complete(
        self, msg: QueueMessage, *, case_id: uuid.UUID | None, outcome: str = "processed", reason: str | None = None
    ) -> None: ...

    def abandon(self, msg: QueueMessage, *, count_delivery: bool, error: str | None = None) -> int:
        """Return the message to the queue; returns the new delivery count."""
        ...

    def dead_letter(self, msg: QueueMessage, *, reason_code: str, detail: str) -> None: ...
