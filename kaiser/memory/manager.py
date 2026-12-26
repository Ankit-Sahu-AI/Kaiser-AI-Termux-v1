"""Unified MemoryManager combining SQLite, TF-IDF semantic search, and kaiser_memory.md sync."""

from __future__ import annotations

import datetime
import json
import re
import shutil
from pathlib import Path
from typing import Any

from kaiser.config import LEGACY_MEMORY_PATHS
from kaiser.core.events import EventBus
from kaiser.memory.embeddings import SemanticIndex, text_similarity
from kaiser.memory.sanitizer import sanitize_for_memory
from kaiser.memory.store import MemoryStore

DEFAULT_MEMORY_TEMPLATE = """# Kaiser AI — Persistent Self-Improving Memory & Rules

## Learned Rules & Workflow
- Always reply concisely in clear, natural language matching the configured preference.
- Save newly created projects inside `workspace/<project_name>/` unless another path is specified.
- Keep background tool/command logs separate from the final answer.
- After building a script or website, verify it works and provide exact instructions or localhost URL.

## User Preferences
- Owner is Ankit Sahu (BCA student, Android Termux developer).

## Completed Projects & Milestones
"""

SECTION_HEADERS: dict[str, str] = {
    "rules": "## Learned Rules & Workflow",
    "preferences": "## User Preferences",
    "projects": "## Completed Projects & Milestones",
    "facts": "## Knowledge & Facts",
}

_AUTO_RULE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\byaad\s+rakhna\b", re.IGNORECASE),
    re.compile(r"\byaad\s+rakh\b", re.IGNORECASE),
    re.compile(r"\bremember\s+that\b", re.IGNORECASE),
    re.compile(r"\bremember\s*:", re.IGNORECASE),
    re.compile(r"\brule\s*:", re.IGNORECASE),
    re.compile(r"\bnever\s+forget\b", re.IGNORECASE),
    re.compile(r"\bfrom\s+now\s+on\b", re.IGNORECASE),
    re.compile(r"\baage\s+se\b", re.IGNORECASE),
)

# Noisy low-signal prompts that should NOT pollute project milestone memory.
_NOISY_PROMPTS: frozenset[str] = frozenset(
    {"continue", "ok", "okay", "yes", "hn", "haan", "next", "go", "start_server", "retry", "resume"}
)


class MemoryManager:
    """Manages conversation, session, persistent approved memory, and knowledge indexing."""

    def __init__(
        self,
        memory_path: Path,
        db_path: Path,
        session_path: Path,
        max_session_messages: int = 30,
        events: EventBus | None = None,
    ) -> None:
        self.memory_path = memory_path
        self.session_path = session_path
        self.max_session_messages = max_session_messages
        self.events = events or EventBus()
        self.store = MemoryStore(db_path)
        self._mem_index = SemanticIndex()
        self._kb_index = SemanticIndex()

        self._ensure_memory_file()
        self._import_markdown_memories()
        self._rebuild_indexes()

    def close(self) -> None:
        self.store.close()

    def _ensure_memory_file(self) -> None:
        if self.memory_path.is_file():
            return
        for legacy in LEGACY_MEMORY_PATHS:
            try:
                if legacy.is_file() and legacy.resolve() != self.memory_path.resolve():
                    self.memory_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(legacy, self.memory_path)
                    self.events.log("MEMORY", f"Imported legacy memory from {legacy}", level="info")
                    return
            except OSError:
                continue
        self.memory_path.parent.mkdir(parents=True, exist_ok=True)
        self.memory_path.write_text(DEFAULT_MEMORY_TEMPLATE, encoding="utf-8")

    def _import_markdown_memories(self) -> None:
        """Non-destructively import bullet entries from kaiser_memory.md into SQLite."""
        try:
            text = self.memory_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return

        current_section = "rules"
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if line.startswith("## "):
                low = line.lower()
                if "preference" in low:
                    current_section = "preferences"
                elif "project" in low or "milestone" in low:
                    current_section = "projects"
                elif "fact" in low or "knowledge" in low:
                    current_section = "facts"
                else:
                    current_section = "rules"
                continue
            if line.startswith(("- ", "* ")):
                body = line[2:].strip()
                # Strip optional leading [YYYY-MM-DD] date tag when deduplicating.
                body = re.sub(r"^\[\d{4}-\d{2}-\d{2}\]\s*", "", body).strip()
                if len(body) >= 5:
                    safe, _ = sanitize_for_memory(body)
                    self.store.add_memory(safe, section=current_section, importance=3, approved=True)

    def _rebuild_indexes(self) -> None:
        mems = self.store.list_memories(limit=1000)
        self._mem_index.bulk_load((str(m["id"]), f"{m['section']} {m['tags']} {m['content']}") for m in mems)
        kbs = self.store.list_knowledge(limit=1000)
        self._kb_index.bulk_load((str(k["id"]), f"{k['title']} {k['source']} {k['chunk']}") for k in kbs)

    # --- CRUD & Deduplication ---
    def add_rule(
        self,
        note: str,
        section: str = "rules",
        tags: str = "",
        importance: int = 3,
        approved: bool = True,
        sync_markdown: bool = True,
    ) -> bool:
        clean = re.sub(r"\s+", " ", str(note or "")).strip().lstrip("-•* ").strip()
        if len(clean) < 5:
            return False
        if len(clean) > 400:
            clean = clean[:397] + "..."

        # Never persist raw secrets or passwords into ordinary memory.
        safe_clean, had_secrets = sanitize_for_memory(clean)
        if had_secrets:
            self.events.log("SECURITY", "Redacted sensitive credential before saving to memory", level="warn")

        norm_section = section.strip().lower()
        if norm_section not in SECTION_HEADERS:
            norm_section = "rules"

        # Near-duplicate suppression (prevents clutter across repeated tasks).
        existing = self.store.list_memories(section=norm_section, limit=200)
        for item in existing:
            if item["content"].lower() == safe_clean.lower():
                return False
            if text_similarity(item["content"], safe_clean) >= 0.88:
                return False

        mem_id = self.store.add_memory(
            safe_clean,
            section=norm_section,
            tags=tags,
            importance=importance,
            approved=approved,
        )
        if mem_id is None:
            return False

        self._mem_index.add(str(mem_id), f"{norm_section} {tags} {safe_clean}")
        if sync_markdown and approved:
            self._append_to_markdown(safe_clean, norm_section)
        self.events.log("MEMORY", f"Saved [{norm_section} #{mem_id}] {safe_clean[:80]}", level="info")
        return True

    def _append_to_markdown(self, text: str, section: str) -> None:
        self._ensure_memory_file()
        try:
            content = self.memory_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        if text.lower() in content.lower():
            return
        heading = SECTION_HEADERS.get(section, SECTION_HEADERS["rules"])
        bullet = f"- [{datetime.date.today().isoformat()}] {text}"
        if heading in content:
            before, after = content.split(heading, 1)
            next_h = re.search(r"\n##\s+", after)
            if next_h:
                idx = next_h.start()
                updated = after[:idx].rstrip() + f"\n{bullet}\n" + after[idx:]
            else:
                updated = after.rstrip() + f"\n{bullet}\n"
            new_content = before + heading + updated
        else:
            new_content = content.rstrip() + f"\n\n{heading}\n{bullet}\n"
        try:
            self.memory_path.write_text(new_content, encoding="utf-8")
        except OSError:
            pass

    def list_memories(self, section: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        return self.store.list_memories(section=section, limit=limit)

    def edit_memory(self, memory_id: int, new_text: str, section: str | None = None) -> bool:
        safe, _ = sanitize_for_memory(new_text.strip())
        if len(safe) < 3:
            return False
        ok = self.store.update_memory(memory_id, content=safe, section=section)
        if ok:
            self._rebuild_indexes()
        return ok

    def delete_memory(self, memory_id: int) -> bool:
        ok = self.store.delete_memory(memory_id)
        if ok:
            self._mem_index.remove(str(memory_id))
        return ok

    # --- Semantic Retrieval ---
    def search_memories(self, query: str, top_k: int = 6) -> list[dict[str, Any]]:
        if not query.strip():
            return self.store.list_memories(limit=top_k)
        scored = self._mem_index.search(query, top_k=top_k, min_score=0.05)
        all_map = {str(m["id"]): m for m in self.store.list_memories(limit=1000)}
        results: list[dict[str, Any]] = []
        for doc_id, score in scored:
            item = all_map.get(doc_id)
            if item:
                enriched = dict(item)
                enriched["score"] = round(score, 3)
                results.append(enriched)
        # Fallback substring search for exact IDs/symbols missed by stopwords.
        if not results:
            q_low = query.lower()
            for item in all_map.values():
                if q_low in item["content"].lower():
                    enriched = dict(item)
                    enriched["score"] = 0.5
                    results.append(enriched)
                    if len(results) >= top_k:
                        break
        return results

    def index_knowledge(self, source: str, text: str, title: str = "", chunk_size: int = 600) -> int:
        """Split text into overlapping chunks and store in the semantic knowledge index."""
        safe_text, _ = sanitize_for_memory(text)
        clean = re.sub(r"\n{3,}", "\n\n", safe_text).strip()
        if not clean:
            return 0
        added = 0
        step = max(200, chunk_size - 100)
        for idx in range(0, len(clean), step):
            chunk = clean[idx : idx + chunk_size].strip()
            if len(chunk) < 20:
                continue
            kb_id = self.store.add_knowledge(source, chunk, title=title or Path(source).name)
            if kb_id is not None:
                self._kb_index.add(str(kb_id), f"{title} {source} {chunk}")
                added += 1
        return added

    def search_knowledge(self, query: str, top_k: int = 4) -> list[dict[str, Any]]:
        scored = self._kb_index.search(query, top_k=top_k, min_score=0.06)
        if not scored:
            return []
        all_kb = {str(k["id"]): k for k in self.store.list_knowledge(limit=1000)}
        results: list[dict[str, Any]] = []
        for doc_id, score in scored:
            item = all_kb.get(doc_id)
            if item:
                enriched = dict(item)
                enriched["score"] = round(score, 3)
                results.append(enriched)
        return results

    def get_relevant_context(self, query: str, max_chars: int = 2400) -> str:
        """Build compact context combining high-priority rules, relevant memories, and KB hits."""
        parts: list[str] = []
        rules = self.store.list_memories(section="rules", limit=8)
        prefs = self.store.list_memories(section="preferences", limit=5)
        relevant = self.search_memories(query, top_k=5)
        kb_hits = self.search_knowledge(query, top_k=3)

        seen_ids: set[int] = set()
        if rules or prefs:
            parts.append("## Core Rules & Preferences")
            for item in prefs + rules:
                if item["id"] in seen_ids:
                    continue
                seen_ids.add(item["id"])
                parts.append(f"- {item['content']}")

        extra_mems = [m for m in relevant if m["id"] not in seen_ids]
        if extra_mems:
            parts.append("\n## Relevant Memories")
            for item in extra_mems:
                parts.append(f"- ({item['section']}) {item['content']}")

        if kb_hits:
            parts.append("\n## Retrieved Knowledge")
            for hit in kb_hits:
                snippet = hit["chunk"].replace("\n", " ")[:280]
                parts.append(f"- [{hit['title']}] {snippet}")

        summary = self.store.load_summary()
        if summary:
            parts.append(f"\n## Prior Session Summary\n{summary[:600]}")

        combined = "\n".join(parts).strip()
        if len(combined) > max_chars:
            return combined[: max_chars - 30] + "\n... [memory compacted]"
        return combined

    def load_memory_text(self, max_chars: int = 4000) -> str:
        self._ensure_memory_file()
        try:
            text = self.memory_path.read_text(encoding="utf-8", errors="replace").strip()
            if len(text) > max_chars:
                return text[:900] + "\n... [older entries compacted] ...\n" + text[-(max_chars - 950) :]
            return text
        except OSError:
            return ""

    def count_rules(self) -> int:
        return self.store.stats()["memories"]

    def reset_memory(self) -> None:
        self.store.clear_memories()
        self.memory_path.write_text(DEFAULT_MEMORY_TEMPLATE, encoding="utf-8")
        self._import_markdown_memories()
        self._rebuild_indexes()

    def auto_capture_from_turn(self, user_input: str, tools_executed: list[str]) -> None:
        """Selectively capture explicit rules & meaningful project milestones (no spam)."""
        text = user_input.strip()
        low = text.lower().strip(" .!?")
        if len(text) < 12 or low in _NOISY_PROMPTS:
            return

        if any(pat.search(text) for pat in _AUTO_RULE_PATTERNS):
            self.add_rule(f"User rule: {text[:220]}", section="rules", importance=4)

        real_build_tools = {"write_file", "edit_file", "start_server"}
        executed_valid = [t for t in tools_executed if "." not in t]
        if any(t in real_build_tools for t in executed_valid) and len(text) >= 18:
            unique_tools = ", ".join(dict.fromkeys(executed_valid))
            self.add_rule(
                f"Task: '{text[:120]}' (tools: {unique_tools})",
                section="projects",
                importance=2,
            )

    # --- Session Management & Summarization ---
    def load_session(self) -> list[dict[str, str]]:
        msgs = self.store.load_session_messages(limit=self.max_session_messages)
        if msgs:
            return msgs
        # Fallback import from legacy session.json
        if self.session_path.is_file():
            try:
                raw = json.loads(self.session_path.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    valid = [
                        {"role": str(m["role"]), "content": str(m["content"])}
                        for m in raw
                        if isinstance(m, dict)
                        and m.get("role") in ("user", "assistant")
                        and isinstance(m.get("content"), str)
                    ]
                    if valid:
                        self.store.save_session_messages(valid, max_keep=self.max_session_messages)
                        return valid[-self.max_session_messages :]
            except (OSError, json.JSONDecodeError):
                pass
        return []

    def save_session(self, conversation: list[dict[str, Any]]) -> None:
        trimmed = [
            {"role": str(m["role"]), "content": str(m["content"])}
            for m in conversation
            if m.get("role") in ("user", "assistant") and m.get("content")
        ]
        if len(trimmed) > self.max_session_messages:
            older = trimmed[: -self.max_session_messages]
            self._update_extractive_summary(older)
            trimmed = trimmed[-self.max_session_messages :]

        self.store.save_session_messages(trimmed, max_keep=self.max_session_messages)
        try:
            self.session_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.session_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(trimmed, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.session_path)
        except OSError:
            pass

    def _update_extractive_summary(self, dropped_messages: list[dict[str, str]]) -> None:
        """Compact older conversation turns into a concise extractive rolling summary."""
        existing = self.store.load_summary()
        snippets: list[str] = []
        for m in dropped_messages:
            if m["role"] == "user":
                line = re.sub(r"\s+", " ", m["content"]).strip()[:110]
                snippets.append(f"User asked: {line}")
        if not snippets:
            return
        merged = (existing + "\n" + "\n".join(snippets)).strip()
        if len(merged) > 1200:
            merged = "... " + merged[-1180:]
        self.store.save_summary(merged)

    def clear_session(self) -> None:
        self.store.clear_session()
        try:
            if self.session_path.exists():
                self.session_path.unlink()
        except OSError:
            pass
