"""Cooperative cancellation token for safe interruption across threads and steps."""

from __future__ import annotations

import threading
import time


class CancellationError(RuntimeError):
    """Raised when an operation is cancelled via CancellationToken."""


class CancellationToken:
    def __init__(self, timeout_seconds: float | None = None) -> None:
        self._event = threading.Event()
        self._reason = ""
        self._deadline: float | None = (
            (time.monotonic() + timeout_seconds) if timeout_seconds and timeout_seconds > 0 else None
        )

    def cancel(self, reason: str = "Cancelled by user") -> None:
        self._reason = reason
        self._event.set()

    @property
    def is_cancelled(self) -> bool:
        if self._event.is_set():
            return True
        if self._deadline is not None and time.monotonic() >= self._deadline:
            self._reason = self._reason or "Execution deadline exceeded"
            self._event.set()
            return True
        return False

    @property
    def reason(self) -> str:
        return self._reason or "Cancelled"

    def remaining_seconds(self) -> float | None:
        if self._deadline is None:
            return None
        return max(0.0, self._deadline - time.monotonic())

    def raise_if_cancelled(self) -> None:
        if self.is_cancelled:
            raise CancellationError(self.reason)
