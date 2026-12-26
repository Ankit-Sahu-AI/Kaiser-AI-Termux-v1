"""Thread-safe SQLite persistent storage for memories, knowledge, sessions, and execution history."""

from __future__ import annotations

import datetime
import hashlib
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _norm_hash(text: str) -> str:
    normalized = " ".join(text.lower().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]


class MemoryStore:
    """Lightweight SQLite backend using Python's built-in sqlite3 module."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    section TEXT NOT NULL DEFAULT 'rules',
                    content TEXT NOT NULL,
                    norm_hash TEXT NOT NULL UNIQUE,
                    tags TEXT NOT NULL DEFAULT '',
                    importance INTEGER NOT NULL DEFAULT 3,
                    approved INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS knowledge (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    chunk TEXT NOT NULL,
                    norm_hash TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS session_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL DEFAULT 'default',
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS session_summaries (
                    session_id TEXT PRIMARY KEY,
                    summary TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS execution_history (
                    run_id TEXT PRIMARY KEY,
                    request TEXT NOT NULL,
                    reply_preview TEXT NOT NULL,
                    agents_used TEXT NOT NULL,
                    tools_count INTEGER NOT NULL DEFAULT 0,
                    provider TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    tier TEXT NOT NULL DEFAULT '',
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    elapsed_seconds REAL NOT NULL DEFAULT 0.0,
                    status TEXT NOT NULL DEFAULT 'succeeded',
                    created_at TEXT NOT NULL
                );
                """
            )

    # --- Memories CRUD ---
    def add_memory(
        self,
        content: str,
        section: str = "rules",
        tags: str = "",
        importance: int = 3,
        approved: bool = True,
    ) -> int | None:
        h = _norm_hash(content)
        now = _now_iso()
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                INSERT OR IGNORE INTO memories
                    (section, content, norm_hash, tags, importance, approved, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (section, content, h, tags, max(1, min(5, importance)), 1 if approved else 0, now, now),
            )
            if cur.rowcount == 0:
                return None
            return int(cur.lastrowid)

    def list_memories(self, section: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            if section:
                rows = self._conn.execute(
                    "SELECT * FROM memories WHERE section = ? ORDER BY importance DESC, id DESC LIMIT ?",
                    (section, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM memories ORDER BY section, importance DESC, id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def get_memory(self, memory_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        return dict(row) if row else None

    def update_memory(
        self,
        memory_id: int,
        content: str | None = None,
        section: str | None = None,
        tags: str | None = None,
        importance: int | None = None,
    ) -> bool:
        existing = self.get_memory(memory_id)
        if not existing:
            return False
        new_content = content if content is not None else existing["content"]
        new_section = section if section is not None else existing["section"]
        new_tags = tags if tags is not None else existing["tags"]
        new_imp = max(1, min(5, importance)) if importance is not None else existing["importance"]
        h = _norm_hash(new_content)
        with self._lock, self._conn:
            try:
                cur = self._conn.execute(
                    """
                    UPDATE memories
                    SET content = ?, norm_hash = ?, section = ?, tags = ?, importance = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (new_content, h, new_section, new_tags, new_imp, _now_iso(), memory_id),
                )
                return cur.rowcount > 0
            except sqlite3.IntegrityError:
                return False

    def delete_memory(self, memory_id: int) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
            return cur.rowcount > 0

    def clear_memories(self) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM memories")

    # --- Knowledge Index ---
    def add_knowledge(self, source: str, chunk: str, title: str = "") -> int | None:
        h = _norm_hash(f"{source}:{chunk}")
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                INSERT OR IGNORE INTO knowledge (source, title, chunk, norm_hash, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (source, title, chunk, h, _now_iso()),
            )
            if cur.rowcount == 0:
                return None
            return int(cur.lastrowid)

    def list_knowledge(self, limit: int = 500) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM knowledge ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def delete_knowledge_source(self, source: str) -> int:
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM knowledge WHERE source = ?", (source,))
            return cur.rowcount

    # --- Sessions ---
    def save_session_messages(
        self,
        messages: list[dict[str, Any]],
        session_id: str = "default",
        max_keep: int = 30,
    ) -> None:
        trimmed = messages[-max_keep:]
        now = _now_iso()
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM session_messages WHERE session_id = ?", (session_id,))
            for msg in trimmed:
                role = str(msg.get("role", ""))
                content = str(msg.get("content", ""))
                if role in ("user", "assistant") and content:
                    self._conn.execute(
                        "INSERT INTO session_messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                        (session_id, role, content, now),
                    )

    def load_session_messages(self, session_id: str = "default", limit: int = 30) -> list[dict[str, str]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT role, content FROM session_messages
                WHERE session_id = ?
                ORDER BY id ASC
                """,
                (session_id,),
            ).fetchall()
        items = [{"role": str(r["role"]), "content": str(r["content"])} for r in rows]
        return items[-limit:]

    def clear_session(self, session_id: str = "default") -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM session_messages WHERE session_id = ?", (session_id,))
            self._conn.execute("DELETE FROM session_summaries WHERE session_id = ?", (session_id,))

    def save_summary(self, summary: str, session_id: str = "default") -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO session_summaries (session_id, summary, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET summary = excluded.summary, updated_at = excluded.updated_at
                """,
                (session_id, summary, _now_iso()),
            )

    def load_summary(self, session_id: str = "default") -> str:
        with self._lock:
            row = self._conn.execute(
                "SELECT summary FROM session_summaries WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return str(row["summary"]) if row else ""

    # --- Execution History ---
    def record_execution(
        self,
        run_id: str,
        request: str,
        reply_preview: str,
        agents_used: list[str],
        tools_count: int,
        provider: str,
        model: str,
        tier: str,
        input_tokens: int,
        output_tokens: int,
        elapsed_seconds: float,
        status: str = "succeeded",
    ) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO execution_history
                    (run_id, request, reply_preview, agents_used, tools_count, provider, model,
                     tier, input_tokens, output_tokens, elapsed_seconds, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    request[:500],
                    reply_preview[:400],
                    json.dumps(agents_used),
                    tools_count,
                    provider,
                    model,
                    tier,
                    input_tokens,
                    output_tokens,
                    round(elapsed_seconds, 3),
                    status,
                    _now_iso(),
                ),
            )

    def list_executions(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM execution_history ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            try:
                d["agents_used"] = json.loads(d.get("agents_used") or "[]")
            except json.JSONDecodeError:
                d["agents_used"] = []
            out.append(d)
        return out

    def stats(self) -> dict[str, int]:
        with self._lock:
            mem_cnt = int(self._conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0])
            kb_cnt = int(self._conn.execute("SELECT COUNT(*) FROM knowledge").fetchone()[0])
            msg_cnt = int(self._conn.execute("SELECT COUNT(*) FROM session_messages").fetchone()[0])
            run_cnt = int(self._conn.execute("SELECT COUNT(*) FROM execution_history").fetchone()[0])
        return {
            "memories": mem_cnt,
            "knowledge_chunks": kb_cnt,
            "session_messages": msg_cnt,
            "executions": run_cnt,
        }
