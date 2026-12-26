# PERFORMANCE_REPORT.md — Kaiser AI v3.1 Measured Resource Profile

> **Environment:** Linux x86_64, Python 3.12.16, 4 CPU cores  
> **Command:** `python3 -m kaiser --eval`  
> **Date:** 2026-12-26

> [!NOTE]
> These measurements were captured on the remote Linux VM. Real Android Termux devices (Snapdragon/MediaTek ARM cores, flash storage, thermal throttling) will typically show higher absolute latencies, especially for cold startup and SQLite fsyncs, though relative memory footprint stays tiny due to zero third-party dependencies.

---

## 1. Real Measured Metrics

| Metric | Measured Value | Notes |
|---|---:|---|
| Cold CLI startup (`python3 -m kaiser --version`) | **248.5 ms** | Zero third-party imports (`openai`, `requests`, `dotenv` not loaded) |
| Python heap (current, post-benchmark) | **0.199 MB** | Measured via `tracemalloc` |
| Python heap (peak, 100 docs + TF-IDF index) | **0.296 MB** | Pure Python dicts + SQLite C extension |
| SQLite 100 inserts (WAL + `synchronous=NORMAL`) | **16.76 ms** (~5,966 inserts/sec) | Includes index maintenance |
| TF-IDF hybrid search (50 queries over 100 memories) | **343.76 ms** | **6.88 ms/query average** |

---

## 2. Mobile / Termux Optimizations Applied

- **Zero Mandatory Dependencies**: Eliminates `pydantic-core`, `httpx`, `openai`, and `numpy` memory/install overhead.
- **SQLite Tuning**: Enabled `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=NORMAL`, and added targeted indexes (`idx_memories_section_imp`, `idx_session_sid`, `idx_exec_created`, `idx_managed_subtasks_tid`).
- **Bounded Concurrency**: Automatically caps concurrent DAG workers to `2` on Termux (`recommended_worker_count()`), preventing RAM spikes and thermal throttling.
- **Opt-in Heavy Features**: MCP plugins (`mcp_servers.json`), neural `EmbeddingProvider`, and background `TaskManager` execution are **disabled by default**.
- **Non-blocking Cancel Shutdown**: Cancelled thread pools invoke `shutdown(wait=False, cancel_futures=True)`.
- **Token & Context Budgeting**: `compact_tool_output()` and `trim_messages()` cap prompt size for free-tier TPM limits (e.g., Groq 6k TPM).
- **Fast-Path Orchestration**: Simple greetings/Q&A bypass planner, parallel threads, review loop, and LLM synthesis.

---

## 3. Identified Optimization Opportunities (Next Iteration)

- **Query Bottleneck (`6.88 ms/query`)**: `MemoryManager.search_memories()` currently queries `store.list_memories(limit=1000)` from SQLite on every search call. Adding a lightweight cached in-memory metadata map (invalidated on CRUD writes) would reduce average query latency below ~1 ms.
- **Incremental TF-IDF Updates**: Currently `SemanticIndex.rebuild()` recomputes full weights after edits/deletions (negligible under 1,000 memories, worth incrementalizing above 5,000).
