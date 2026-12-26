"""Thread-safe SQLite MemoryStore v3.1 with indexes, expiration TTL, metadata filtering, and task tables."""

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
    """Lightweight indexed SQLite backend using Python's built-in sqlite3 module."""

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
                PRAGMA synchronous=NORMAL;
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    section TEXT NOT NULL DEFAULT 'rules',
                    content TEXT NOT NULL,
                    norm_hash TEXT NOT NULL UNIQUE,
                    tags TEXT NOT NULL DEFAULT '',
                    importance INTEGER NOT NULL DEFAULT 3,
                    approved INTEGER NOT NULL DEFAULT 1,
                    expires_at TEXT DEFAULT NULL,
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
                CREATE TABLE IF NOT EXISTS managed_tasks (
                    task_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    goal TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    progress REAL NOT NULL DEFAULT 0.0,
                    plan_json TEXT NOT NULL DEFAULT '{}',
                    last_error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS managed_subtasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    subtask_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    agent_name TEXT NOT NULL,
                    instruction TEXT NOT NULL,
                    depends_on TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'pending',
                    output TEXT NOT NULL DEFAULT '',
                    side_effects TEXT NOT NULL DEFAULT '[]',
                    error TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    UNIQUE(task_id, subtask_id)
                );
                CREATE INDEX IF NOT EXISTS idx_memories_section_imp ON memories(section, importance DESC);
                CREATE INDEX IF NOT EXISTS idx_session_sid ON session_messages(session_id, id);
                CREATE INDEX IF NOT EXISTS idx_exec_created ON execution_history(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_managed_subtasks_tid ON managed_subtasks(task_id);
                """
            )
            # Safe migration for v3.0 databases lacking `expires_at` column.
            cols = {str(r["name"]) for r in self._conn.execute("PRAGMA table_info(memories)").fetchall()}
            if "expires_at" not in cols:
                self._conn.execute("ALTER TABLE memories ADD COLUMN expires_at TEXT DEFAULT NULL")

    # --- Memories CRUD & Expiration ---
    def add_memory(
        self,
        content: str,
        section: str = "rules",
        tags: str = "",
        importance: int = 3,
        approved: bool = True,
        ttl_days: int | None = None,
    ) -> int | None:
        h = _norm_hash(content)
        now_dt = datetime.datetime.now(datetime.timezone.utc)
        now = now_dt.isoformat(timespec="seconds")
        expires_at = (
            (now_dt + datetime.timedelta(days=ttl_days)).isoformat(timespec="seconds")
            if ttl_days and ttl_days > 0
            else None
        )
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                INSERT OR IGNORE INTO memories
                    (section, content, norm_hash, tags, importance, approved, expires_at, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (section, content, h, tags, max(1, min(5, importance)), 1 if approved else 0, expires_at, now, now),
            )
            if cur.rowcount == 0:
                return None
            return int(cur.lastrowid)

    def purge_expired(self) -> int:
        now = _now_iso()
        with self._lock, self._conn:
            cur = self._conn.execute(
                "DELETE FROM memories WHERE expires_at IS NOT NULL AND expires_at <= ?",
                (now,),
            )
            return int(cur.rowcount)

    def list_memories(
        self,
        section: str | None = None,
        tag: str | None = None,
        min_importance: int = 1,
        include_expired: bool = False,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = ["importance >= ?"]
        params: list[Any] = [max(1, min_importance)]
        if section:
            clauses.append("section = ?")
            params.append(section)
        if tag:
            clauses.append("LOWER(tags) LIKE ?")
            params.append(f"%{tag.lower()}%")
        if not include_expired:
            clauses.append("(expires_at IS NULL OR expires_at > ?)")
            params.append(_now_iso())
        where = " AND ".join(clauses)
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM memories WHERE {where} ORDER BY importance DESC, id DESC LIMIT ?",
                params,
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
            self._conn.executemany(
                "INSERT INTO session_messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                [
                    (session_id, str(m["role"]), str(m["content"]), now)
                    for m in trimmed
                    if m.get("role") in ("user", "assistant") and m.get("content")
                ],
            )

    def load_session_messages(self, session_id: str = "default", limit: int = 30) -> list[dict[str, str]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT role, content FROM session_messages WHERE session_id = ? ORDER BY id ASC",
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

    # --- Managed Persistent Tasks (v3.1) ---
    def upsert_managed_task(
        self,
        task_id: str,
        title: str,
        goal: str,
        status: str,
        progress: float,
        plan_json: str,
        last_error: str = "",
    ) -> None:
        now = _now_iso()
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO managed_tasks (task_id, title, goal, status, progress, plan_json, last_error, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    status=excluded.status,
                    progress=excluded.progress,
                    plan_json=excluded.plan_json,
                    last_error=excluded.last_error,
                    updated_at=excluded.updated_at
                """,
                (task_id, title, goal, status, round(progress, 3), plan_json, last_error[:300], now, now),
            )

    def upsert_managed_subtask(
        self,
        task_id: str,
        subtask_id: str,
        title: str,
        agent_name: str,
        instruction: str,
        depends_on: list[str],
        status: str,
        output: str = "",
        side_effects: list[str] | None = None,
        error: str = "",
    ) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO managed_subtasks
                    (task_id, subtask_id, title, agent_name, instruction, depends_on, status, output, side_effects, error, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id, subtask_id) DO UPDATE SET
                    status=excluded.status,
                    output=excluded.output,
                    side_effects=excluded.side_effects,
                    error=excluded.error,
                    updated_at=excluded.updated_at
                """,
                (
                    task_id,
                    subtask_id,
                    title,
                    agent_name,
                    instruction,
                    json.dumps(depends_on),
                    status,
                    output[:8000],
                    json.dumps(side_effects or []),
                    error[:300],
                    _now_iso(),
                ),
            )

    def get_managed_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM managed_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if not row:
                return None
            subs = self._conn.execute(
                "SELECT * FROM managed_subtasks WHERE task_id = ? ORDER BY id ASC",
                (task_id,),
            ).fetchall()
        data = dict(row)
        data["subtasks"] = []
        for s in subs:
            sd = dict(s)
            sd["depends_on"] = json.loads(sd.get("depends_on") or "[]")
            sd["side_effects"] = json.loads(sd.get("side_effects") or "[]")
            data["subtasks"].append(sd)
        return data

    def list_managed_tasks(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT task_id, title, status, progress, last_error, updated_at FROM managed_tasks ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def stats(self) -> dict[str, int]:
        with self._lock:
            mem_cnt = int(self._conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0])
            kb_cnt = int(self._conn.execute("SELECT COUNT(*) FROM knowledge").fetchone()[0])
            msg_cnt = int(self._conn.execute("SELECT COUNT(*) FROM session_messages").fetchone()[0])
            run_cnt = int(self._conn.execute("SELECT COUNT(*) FROM execution_history").fetchone()[0])
            task_cnt = int(self._conn.execute("SELECT COUNT(*) FROM managed_tasks").fetchone()[0])
        return {
            "memories": mem_cnt,
            "knowledge_chunks": kb_cnt,
            "session_messages": msg_cnt,
            "executions": run_cnt,
            "managed_tasks": task_cnt,
        }
