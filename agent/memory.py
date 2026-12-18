"""
memory.py — Kaiser AI ka persistent Memory & Session Engine.
1. `kaiser_memory.md`: Learned rules, preferences, aur completed projects automatically save karta hai.
2. `session.json`: Conversation history har turn ke baad save karta hai taaki restart par wahin se resume ho.
"""

from __future__ import annotations

import datetime
import json
import re
import shutil
from pathlib import Path
from typing import Any

from config import LEGACY_MEMORY_PATHS, MAX_SESSION_MESSAGES, MEMORY_FILE, SESSION_FILE
from ui import UI

DEFAULT_MEMORY_TEMPLATE = """# Kaiser AI — Persistent Self-Improving Memory & Rules

## Learned Rules & Workflow
- Always reply to the user in clear, natural Hinglish with emojis.
- Save newly created projects inside `~/agent/workspace/<project_name>/` unless user specifies another path.
- Keep background tool/command logs separate from the clean natural-language final reply.
- After building a script or website, verify it works and give the user direct instructions or localhost URL.

## User Preferences
- Owner is Ankit Sahu (first-year BCA student, Android Termux developer on POCO F6).

## Completed Projects & Milestones
"""

SECTION_HEADERS: dict[str, str] = {
    "rules": "## Learned Rules & Workflow",
    "preferences": "## User Preferences",
    "projects": "## Completed Projects & Milestones",
}

_AUTO_RULE_PATTERNS: tuple[str, ...] = (
    r"\byaad\s+rakhna\b",
    r"\byaad\s+rakh\b",
    r"\bhamesha\b",
    r"\bremember\s+that\b",
    r"\bremember\s*:",
    r"\brule\s*:",
    r"\bnever\s+forget\b",
    r"\bfrom\s+now\s+on\b",
    r"\baage\s+se\b",
)


class MemoryManager:
    def __init__(
        self,
        memory_path: Path = MEMORY_FILE,
        session_path: Path = SESSION_FILE,
    ) -> None:
        self.memory_path = memory_path
        self.session_path = session_path
        self._ensure_memory_file()

    def _ensure_memory_file(self) -> None:
        if self.memory_path.exists():
            return
        for legacy in LEGACY_MEMORY_PATHS:
            try:
                if legacy.is_file() and legacy.resolve() != self.memory_path.resolve():
                    shutil.copy2(legacy, self.memory_path)
                    UI.log("MEMORY", f"Imported existing memory from {legacy}", UI.MAGENTA)
                    return
            except OSError:
                continue
        self.memory_path.write_text(DEFAULT_MEMORY_TEMPLATE, encoding="utf-8")

    def load_memory_text(self, max_chars: int = 3800) -> str:
        self._ensure_memory_file()
        try:
            text = self.memory_path.read_text(encoding="utf-8", errors="replace").strip()
            if len(text) > max_chars:
                return text[:900] + "\n... [older entries compacted] ...\n" + text[-(max_chars - 950) :]
            return text
        except OSError:
            return ""

    def add_rule(self, note: str, section: str = "rules") -> bool:
        self._ensure_memory_file()
        clean = re.sub(r"\s+", " ", str(note or "")).strip().lstrip("-•* ").strip()
        if len(clean) < 5:
            return False
        if len(clean) > 260:
            clean = clean[:257] + "..."

        try:
            content = self.memory_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False

        if clean.lower() in content.lower():
            return False

        heading = SECTION_HEADERS.get(section.strip().lower(), SECTION_HEADERS["rules"])
        date_str = datetime.date.today().isoformat()
        bullet = f"- [{date_str}] {clean}"

        if heading in content:
            before, after = content.split(heading, 1)
            next_heading = re.search(r"\n##\s+", after)
            if next_heading:
                idx = next_heading.start()
                updated_after = after[:idx].rstrip() + f"\n{bullet}\n" + after[idx:]
            else:
                updated_after = after.rstrip() + f"\n{bullet}\n"
            new_content = before + heading + updated_after
        else:
            new_content = content.rstrip() + f"\n\n{heading}\n{bullet}\n"

        try:
            self.memory_path.write_text(new_content, encoding="utf-8")
            UI.log("MEMORY", f"Saved [{section}] -> {clean}", UI.MAGENTA)
            return True
        except OSError:
            return False

    def auto_capture_from_turn(self, user_input: str, tools_executed: list[str]) -> None:
        text = user_input.strip()
        if any(re.search(pat, text, flags=re.IGNORECASE) for pat in _AUTO_RULE_PATTERNS):
            self.add_rule(f"User rule: {text[:180]}", section="rules")

        build_tools = {"write_file", "edit_file", "start_server"}
        if any(t in build_tools for t in tools_executed):
            unique_tools = ", ".join(dict.fromkeys(tools_executed))
            self.add_rule(
                f"Completed task: '{text[:110]}' (tools: {unique_tools})",
                section="projects",
            )

    def count_rules(self) -> int:
        self._ensure_memory_file()
        try:
            lines = self.memory_path.read_text(encoding="utf-8", errors="replace").splitlines()
            return sum(1 for line in lines if line.strip().startswith("- "))
        except OSError:
            return 0

    def reset_memory(self) -> None:
        self.memory_path.write_text(DEFAULT_MEMORY_TEMPLATE, encoding="utf-8")

    def load_session(self) -> list[dict[str, Any]]:
        if not self.session_path.exists():
            return []
        try:
            raw = json.loads(self.session_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                valid = [
                    m for m in raw
                    if isinstance(m, dict)
                    and m.get("role") in ("user", "assistant")
                    and isinstance(m.get("content"), str)
                ]
                return valid[-MAX_SESSION_MESSAGES:]
        except (OSError, json.JSONDecodeError):
            pass
        return []

    def save_session(self, conversation: list[dict[str, Any]]) -> None:
        trimmed = conversation[-MAX_SESSION_MESSAGES:]
        try:
            self.session_path.write_text(
                json.dumps(trimmed, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass

    def clear_session(self) -> None:
        try:
            if self.session_path.exists():
                self.session_path.unlink()
        except OSError:
            pass
