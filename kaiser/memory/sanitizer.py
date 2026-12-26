"""Sensitive credential detection & redaction to protect persistent memory."""

from __future__ import annotations

import re

_CREDENTIAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z\-_]{25,}")),
    ("groq_api_key", re.compile(r"gsk_[0-9A-Za-z]{20,}")),
    ("nvidia_api_key", re.compile(r"nvapi-[0-9A-Za-z\-_]{20,}")),
    ("openrouter_key", re.compile(r"sk-or-v1-[0-9A-Za-z]{20,}")),
    ("anthropic_key", re.compile(r"sk-ant-[0-9A-Za-z\-_]{20,}")),
    ("openai_key", re.compile(r"sk-[0-9A-Za-z\-_]{24,}")),
    ("github_token", re.compile(r"(?:ghp_[0-9A-Za-z]{20,}|github_pat_[0-9A-Za-z_]{20,})")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("jwt_token", re.compile(r"eyJ[A-Za-z0-9\-_]{10,}\.eyJ[A-Za-z0-9\-_]{10,}\.[A-Za-z0-9\-_]{10,}")),
    ("secret_assignment", re.compile(r"(?i)\b(api[_-]?key|password|passwd|secret|access[_-]?token|auth[_-]?token)\s*[:=]\s*['\"]?([^\s'\"]{8,})")),
    ("bearer_token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-_\.]{16,}")),
)


def contains_sensitive_data(text: str) -> list[str]:
    """Return list of credential pattern names found in text."""
    hits: list[str] = []
    if not text:
        return hits
    for name, pattern in _CREDENTIAL_PATTERNS:
        if pattern.search(text):
            hits.append(name)
    return hits


def sanitize_for_memory(text: str) -> tuple[str, bool]:
    """Redact any credentials found in text. Returns (safe_text, had_secrets)."""
    if not text:
        return "", False
    cleaned = text
    redacted = False
    for name, pattern in _CREDENTIAL_PATTERNS:
        if not pattern.search(cleaned):
            continue
        redacted = True
        if name == "secret_assignment":
            cleaned = pattern.sub(lambda m: f"{m.group(1)}=[REDACTED]", cleaned)
        else:
            cleaned = pattern.sub("[REDACTED_SECRET]", cleaned)
    return cleaned, redacted
