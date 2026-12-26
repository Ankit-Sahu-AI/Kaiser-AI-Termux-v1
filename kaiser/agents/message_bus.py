"""Thread-safe inter-agent message bus for collaborative context sharing."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentMessage:
    sender: str
    recipient: str  # specialist name or "broadcast"
    topic: str
    content: str
    meta: dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)


class MessageBus:
    """In-memory scoped mailbox enabling structured agent-to-agent collaboration."""

    def __init__(self, max_messages: int = 100) -> None:
        self._lock = threading.Lock()
        self._max = max(10, max_messages)
        self._messages: list[AgentMessage] = []

    def publish(
        self,
        sender: str,
        topic: str,
        content: str,
        recipient: str = "broadcast",
        meta: dict[str, Any] | None = None,
    ) -> AgentMessage:
        msg = AgentMessage(
            sender=sender,
            recipient=recipient,
            topic=topic,
            content=str(content)[:3000],
            meta=meta or {},
        )
        with self._lock:
            self._messages.append(msg)
            if len(self._messages) > self._max:
                self._messages = self._messages[-self._max :]
        return msg

    def get_for(self, agent_name: str, limit: int = 8) -> list[AgentMessage]:
        with self._lock:
            relevant = [
                m for m in self._messages
                if m.recipient in ("broadcast", agent_name) and m.sender != agent_name
            ]
            return relevant[-limit:]

    def snapshot(self, limit: int = 20) -> list[AgentMessage]:
        with self._lock:
            return list(self._messages[-limit:])

    def clear(self) -> None:
        with self._lock:
            self._messages.clear()
