"""Lightweight publish/subscribe event bus decoupling core logic from UI."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class Event:
    kind: str  # e.g., "log", "tool", "agent_start", "agent_end", "stream", "plan", "error"
    tag: str
    message: str
    level: str = "info"  # "debug" | "info" | "warn" | "error" | "success"
    meta: dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)


EventListener = Callable[[Event], None]


class EventBus:
    """Thread-safe observer bus used by LLM router, tools, agents, and orchestrator."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._listeners: list[EventListener] = []

    def subscribe(self, listener: EventListener) -> None:
        with self._lock:
            if listener not in self._listeners:
                self._listeners.append(listener)

    def unsubscribe(self, listener: EventListener) -> None:
        with self._lock:
            if listener in self._listeners:
                self._listeners.remove(listener)

    def emit(
        self,
        kind: str,
        tag: str,
        message: str,
        level: str = "info",
        meta: dict[str, Any] | None = None,
    ) -> None:
        event = Event(kind=kind, tag=tag, message=message, level=level, meta=meta or {})
        with self._lock:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(event)
            except Exception:
                # Never allow a UI/logging listener failure to crash agent execution.
                pass

    def log(self, tag: str, message: str, level: str = "info", **meta: Any) -> None:
        self.emit("log", tag, message, level=level, meta=meta)
