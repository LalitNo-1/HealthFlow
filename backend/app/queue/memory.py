"""In-memory queue (tests / experiments). Not durable."""

from __future__ import annotations

import uuid
from collections import deque
from typing import Any

from app.queue.base import QueueMessage


class InMemoryQueue:
    def __init__(self) -> None:
        self._q: deque[QueueMessage] = deque()
        self.completed: list[tuple[QueueMessage, str, str | None]] = []
        self.dead: list[tuple[QueueMessage, str]] = []

    def send(self, envelope: dict[str, Any]) -> None:
        self._q.append(QueueMessage(str(uuid.uuid4()), envelope["event_id"], envelope, 0))

    def receive(self, max_messages: int) -> list[QueueMessage]:
        out = []
        while self._q and len(out) < max_messages:
            out.append(self._q.popleft())
        return out

    def complete(self, msg, *, case_id=None, outcome="processed", reason=None) -> None:
        self.completed.append((msg, outcome, reason))

    def abandon(self, msg, *, count_delivery: bool, error=None) -> int:
        if count_delivery:
            msg.delivery_count += 1
        self._q.append(msg)
        return msg.delivery_count

    def dead_letter(self, msg, *, reason_code: str, detail: str) -> None:
        self.dead.append((msg, reason_code))
