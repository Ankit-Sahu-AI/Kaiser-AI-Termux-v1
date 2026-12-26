"""Unit tests for memory persistence, semantic retrieval, dedup, CRUD, and secret sanitization."""

from __future__ import annotations

from pathlib import Path

from kaiser.memory.manager import MemoryManager
from kaiser.memory.sanitizer import contains_sensitive_data, sanitize_for_memory


def _make_memory(tmp_path: Path) -> MemoryManager:
    return MemoryManager(
        memory_path=tmp_path / "kaiser_memory.md",
        db_path=tmp_path / "data" / "kaiser.db",
        session_path=tmp_path / "session.json",
        max_session_messages=6,
    )


def test_memory_secret_redaction(tmp_path: Path) -> None:
    raw = "My Google key is AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz123456 and password=SuperSecretPass123"
    assert contains_sensitive_data(raw)
    safe, redacted = sanitize_for_memory(raw)
    assert redacted is True
    assert "AIzaSyAbCdEf" not in safe
    assert "SuperSecretPass123" not in safe

    mem = _make_memory(tmp_path)
    try:
        assert mem.add_rule(raw, section="rules")
        items = mem.list_memories(section="rules")
        joined = "\n".join(m["content"] for m in items)
        assert "AIzaSyAbCdEf" not in joined
        assert "SuperSecretPass123" not in joined
    finally:
        mem.close()


def test_memory_persistence_dedup_and_crud(tmp_path: Path) -> None:
    mem = _make_memory(tmp_path)
    assert mem.add_rule("Always write pytest tests for every new tool.", section="rules")
    # Exact and near-duplicate rejected
    assert not mem.add_rule("Always write pytest tests for every new tool.", section="rules")
    assert not mem.add_rule("Always write pytest tests for every new tool", section="rules")

    results = mem.search_memories("pytest tests tool", top_k=3)
    assert results
    mem_id = results[0]["id"]
    assert mem.edit_memory(mem_id, "Always write comprehensive pytest unit tests.")
    assert "comprehensive" in mem.store.get_memory(mem_id)["content"]
    mem.close()

    # Reopen from disk to verify restart persistence!
    mem2 = _make_memory(tmp_path)
    try:
        hits = mem2.search_memories("comprehensive pytest", top_k=3)
        assert hits and "comprehensive" in hits[0]["content"]
        assert mem2.delete_memory(mem_id)
        assert mem2.store.get_memory(mem_id) is None
    finally:
        mem2.close()


def test_knowledge_indexing_and_session_summary(tmp_path: Path) -> None:
    mem = _make_memory(tmp_path)
    try:
        doc = (
            "Termux runs a full Linux userland on Android without root access.\n"
            "Use termux-wake-lock to prevent CPU sleep during long-running agent tasks.\n"
            "SQLite WAL mode provides safe concurrent reads on mobile flash storage."
        )
        added = mem.index_knowledge("termux_guide.md", doc, title="Termux Guide")
        assert added >= 1
        hits = mem.search_knowledge("prevent CPU sleep wake lock", top_k=2)
        assert hits
        assert "termux-wake-lock" in hits[0]["chunk"]

        # Trigger rolling extractive summary by exceeding max_session_messages=6
        convo = []
        for i in range(10):
            convo.append({"role": "user", "content": f"Question {i} about python architecture"})
            convo.append({"role": "assistant", "content": f"Answer {i}"})
        mem.save_session(convo)
        assert len(mem.load_session()) == 6
        summary = mem.store.load_summary()
        assert "Question 0" in summary
    finally:
        mem.close()


def test_noisy_auto_capture_ignored(tmp_path: Path) -> None:
    mem = _make_memory(tmp_path)
    try:
        before = mem.count_rules()
        mem.auto_capture_from_turn("continue", ["write_file"])
        mem.auto_capture_from_turn("ok", ["start_server"])
        assert mem.count_rules() == before
        mem.auto_capture_from_turn("Build a responsive dark mode calculator website", ["write_file", "repo_browser.bad"])
        assert mem.count_rules() == before + 1
        projs = mem.list_memories(section="projects")
        assert "repo_browser.bad" not in projs[0]["content"]
    finally:
        mem.close()
