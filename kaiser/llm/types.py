"""Normalized LLM request/response contracts and error hierarchy."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass
class LLMResponse:
    content: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    provider: str = ""
    model: str = ""
    tier: str = "heavy"
    mode: str = "native_tools"  # "native_tools" | "json_fallback" | "direct"
    cached: bool = False
    usage: TokenUsage = field(default_factory=TokenUsage)
    elapsed_seconds: float = 0.0
    finish_reason: str = ""

    def to_legacy_dict(self) -> dict[str, Any]:
        return {
            "content": self.content,
            "tool_calls": self.tool_calls,
            "provider": self.provider,
            "model": self.model,
            "tier": self.tier,
            "mode": self.mode,
            "cached": self.cached,
            "input_tokens": self.usage.input_tokens,
            "output_tokens": self.usage.output_tokens,
            "elapsed": self.elapsed_seconds,
        }


class ProviderError(RuntimeError):
    """Structured error raised by LLM provider adapters."""

    def __init__(
        self,
        message: str,
        provider: str = "",
        model: str = "",
        status_code: int | None = None,
        retryable: bool = True,
        is_rate_limit: bool = False,
        is_daily_limit: bool = False,
        is_not_found: bool = False,
        is_tool_unsupported: bool = False,
        is_connection_error: bool = False,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.model = model
        self.status_code = status_code
        self.retryable = retryable
        self.is_rate_limit = is_rate_limit
        self.is_daily_limit = is_daily_limit
        self.is_not_found = is_not_found
        self.is_tool_unsupported = is_tool_unsupported
        self.is_connection_error = is_connection_error


StreamCallback = Callable[[str], None]
