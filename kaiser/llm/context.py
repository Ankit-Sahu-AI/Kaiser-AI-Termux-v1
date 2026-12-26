"""Context-window estimation, sliding-window trimming, and tool output compaction."""

from __future__ import annotations

import json
from typing import Any


def estimate_tokens(text: Any) -> int:
    """Fast dependency-free token estimator (~4 chars/token for English/code)."""
    if text is None:
        return 0
    if isinstance(text, str):
        return max(1, (len(text) + 3) // 4) if text else 0
    try:
        serialized = json.dumps(text, ensure_ascii=False, default=str)
    except Exception:
        serialized = str(text)
    return max(1, (len(serialized) + 3) // 4) if serialized else 0


def estimate_messages_chars(messages: list[dict[str, Any]]) -> int:
    total = 0
    for msg in messages:
        content = msg.get("content")
        if content:
            total += len(str(content))
        if msg.get("tool_calls"):
            total += len(json.dumps(msg["tool_calls"], default=str))
    return total


def compact_tool_output(text: str, max_chars: int = 4500) -> str:
    """Preserve head and tail of huge tool outputs while staying within budget."""
    raw = str(text)
    if len(raw) <= max_chars:
        return raw
    head = int(max_chars * 0.65)
    tail = max_chars - head - 80
    if tail < 60:
        head = max(40, int(max_chars * 0.5))
        tail = max_chars - head - 60
    if tail < 20:
        return raw[:max_chars] + "\n... [truncated]"
    omitted = len(raw) - head - tail
    return f"{raw[:head]}\n\n... [{omitted} chars compacted to fit context window] ...\n\n{raw[-tail:]}"


def trim_messages(
    messages: list[dict[str, Any]],
    max_chars: int = 24000,
    keep_recent: int = 8,
) -> list[dict[str, Any]]:
    """Trim older non-system messages to stay inside context limits.

    Always preserves system prompt(s) and avoids breaking tool_call/tool pairs.
    """
    if not messages or estimate_messages_chars(messages) <= max_chars:
        return list(messages)

    system_msgs = [m for m in messages if m.get("role") == "system"]
    other_msgs = [m for m in messages if m.get("role") != "system"]

    if not other_msgs:
        return system_msgs

    sys_chars = estimate_messages_chars(system_msgs)
    budget = max(2000, max_chars - sys_chars)

    kept: list[dict[str, Any]] = []
    used = 0
    # Walk backwards so the most recent turns survive.
    for idx in range(len(other_msgs) - 1, -1, -1):
        msg = other_msgs[idx]
        size = estimate_messages_chars([msg])
        if kept and len(kept) >= keep_recent and used + size > budget:
            break
        if kept and used + size > budget and msg.get("role") != "tool":
            break
        kept.append(msg)
        used += size

    kept.reverse()
    # Avoid starting with an orphaned tool message lacking its assistant tool_calls parent.
    while kept and kept[0].get("role") == "tool":
        kept.pop(0)

    if len(kept) < len(other_msgs):
        note = {
            "role": "system",
            "content": f"[Context note: {len(other_msgs) - len(kept)} older message(s) trimmed to fit context budget.]",
        }
        return [*system_msgs, note, *kept]
    return [*system_msgs, *kept]
