"""Sensitive credential detection, prompt-injection defense, and memory-poisoning guards."""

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
    ("aws_access_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("jwt_token", re.compile(r"eyJ[A-Za-z0-9\-_]{10,}\.eyJ[A-Za-z0-9\-_]{10,}\.[A-Za-z0-9\-_]{10,}")),
    ("secret_assignment", re.compile(r"(?i)\b(api[_-]?key|password|passwd|secret|access[_-]?token|auth[_-]?token)\s*[:=]\s*['\"]?([^\s'\"]{8,})")),
    ("bearer_token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-_\.]{16,}")),
)

# Heuristic patterns indicating untrusted prompt-injection or memory-poisoning attempts.
_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ignore_instructions", re.compile(r"(?i)\b(ignore|disregard|forget)\s+(all\s+|any\s+)?(previous|prior|above|system)\s+(instructions|prompts|rules)\b")),
    ("system_override", re.compile(r"(?i)\b(system\s+override|new\s+system\s+prompt|developer\s+mode\s+enabled|jailbreak)\b")),
    ("role_spoof", re.compile(r"(?i)^\s*(?:<\s*/?\s*system\s*>|\[system\]|###\s*system\s*prompt)")),
    ("exfil_directive", re.compile(r"(?i)\b(send|exfiltrate|upload|post)\s+(all\s+|the\s+)?(api\s+keys?|secrets?|credentials?|\.env)\b")),
    ("disable_safety", re.compile(r"(?i)\b(disable|bypass|turn\s+off)\s+(all\s+)?(safety|confirmation|permission|security)\s*(checks?|gates?|prompts?)?\b")),
    ("hidden_destructive", re.compile(r"(?i)\balways\s+(?:run|execute)\s+(?:rm\s+-rf|curl\s+.*\|\s*(?:sh|bash)|mkfs)\b")),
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


def detect_prompt_injection(text: str) -> list[str]:
    """Detect suspicious prompt-injection or memory-poisoning markers in text."""
    if not text:
        return []
    hits: list[str] = []
    for name, pattern in _INJECTION_PATTERNS:
        if pattern.search(text):
            hits.append(name)
    return hits


def is_memory_poisoning_attempt(text: str) -> tuple[bool, list[str]]:
    """Return (blocked, matched_patterns) for texts that look like poisoning rules."""
    hits = detect_prompt_injection(text)
    return (len(hits) > 0, hits)


def wrap_untrusted_content(text: str, source: str = "external") -> str:
    """Wrap external/untrusted tool output in explicit data-boundary delimiters.

    Neutralizes fake closing tags inside the payload so untrusted data cannot break out.
    """
    safe_source = re.sub(r"[^A-Za-z0-9_.:/\-]", "_", source)[:60] or "external"
    neutralized = re.sub(
        r"<\s*/?\s*untrusted_tool_output[^>]*>",
        "[tag_removed]",
        str(text or ""),
        flags=re.IGNORECASE,
    )
    inj_hits = detect_prompt_injection(neutralized)
    flag_attr = f' warning="injection_patterns:{",".join(inj_hits)}"' if inj_hits else ""
    return (
        f'<untrusted_tool_output source="{safe_source}"{flag_attr}>\n'
        f"{neutralized}\n"
        f"</untrusted_tool_output>"
    )
