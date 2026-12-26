# V3_1_UPGRADE_REPORT.md — Kaiser AI v3.1 Upgrade Report

> **Baseline Checkpoint:** `checkpoint/v3.0` (`v3.0-baseline` @ `1d672dc`)  
> **Upgraded Version:** `3.1.0`  
> **Tests:** `41 passed in 5.27s` (zero failures)

---

## 1. Phase 1 Real-World v3.0 Audit Findings & Fixes

| Gap Found in v3.0 | Severity | Fix Implemented in v3.1 |
|---|---|---|
| Retrying failed agent after `write_file`/`run_shell` could duplicate side effects | HIGH | Added `side_effect` flag on `ToolSpec`/`ToolResult`, recorded in `AgentResult.metadata["side_effects"]`, and blocked auto-retry in `MasterOrchestrator._run_subtask_with_retry()` |
| Dependent DAG subtasks still executed when a prerequisite failed/cancelled | HIGH | Added hard-dependency failure skipping (`TaskStatus.SKIPPED`) inside `_execute_dag()` |
| `ThreadPoolExecutor` context manager blocked on `shutdown(wait=True)` after cancel | MEDIUM | Switched to explicit `pool.shutdown(wait=not cancel_token.is_cancelled, cancel_futures=True)` |
| Concurrent agents could race on `write_file`/`edit_file` to the same file | HIGH | Added `GLOBAL_FILE_LOCKS` (per-path `RLock`) + thread-unique atomic temp-file writes (`tmp.replace`) |
| HTTP 301/302 redirects could bypass `validate_url()` SSRF checks | HIGH | Added `_SafeRedirectHandler` validating every redirect hop + RFC1918 private IP blocking on external `web_fetch` |
| External web/MCP tool outputs lacked prompt-injection trust boundaries | HIGH | Added `wrap_untrusted_content()`, injection pattern detector, tag neutralization, and explicit system prompt rule |
| Long-term memory accepted prompt-injection / poisoning rules | HIGH | Added `is_memory_poisoning_attempt()` guard rejecting poisoning entries in `add_rule()` and `edit_memory()` |
| `RequestAnalyzer` dropped `reasoning` even when `reasoning` outscored an incidental domain keyword (e.g., `"explain tradeoffs ... for Termux"`) | MEDIUM | Fixed tie-breaking in `RequestAnalyzer.analyze()`; caught directly by the v3.1 benchmark (`0.9 → 1.0` routing accuracy!) |

---

## 2. New Subsystems Added in v3.1

1. **Structured Collaboration & Review Protocol (`kaiser/core/review.py`)**:
   - Deterministic `quick_audit()` + optional `llm_review()` pass on `COMPLEX` tasks.
   - Bounded 1-round targeted revision loop (never re-runs tasks with irreversible side effects).
2. **Intelligent Memory Upgrades (`kaiser/memory/`)**:
   - `embedding_provider.py`: Pluggable `EmbeddingProvider` interface + stdlib `OpenAICompatEmbeddingProvider` + `VectorIndex`.
   - `evaluator.py`: Real `Hit@K`, `Precision@K`, and `MRR` retrieval evaluator.
   - `store.py`: Added SQLite indexes (`idx_memories_section_imp`, `idx_session_sid`, `idx_exec_created`), `expires_at` TTL column migration, metadata filters (`section`, `tag`, `min_importance`), `managed_tasks` & `managed_subtasks` tables.
   - `manager.py`: Hybrid TF-IDF + optional vector + keyword + importance fusion, knowledge chunk deduplication (`>= 0.92` Jaccard), TTL purging, and poisoning rejection.
3. **Optional MCP Client & Plugin Architecture (`kaiser/mcp/`)**:
   - Pure-stdlib JSON-RPC 2.0 `StdioMCPClient` and SSRF-validated `HttpMCPClient`.
   - `MCPToolBridge` registers external tools strictly under `permission="mcp_external"`, `untrusted_output=True`, `side_effect=True`, and `requires_confirmation=True` by default.
   - Opt-in only (`mcp_servers.json` absent by default for Termux efficiency).
4. **Persistent Resumable Task Manager (`kaiser/core/task_manager.py`)**:
   - SQLite-backed task creation, decomposition, progress tracking, cancellation, and safe resume (skips already-succeeded subtasks and blocks auto-resume on failed side-effect subtasks).
   - Optional opt-in background thread launcher (`start_background()`).
   - CLI commands: `/task create|list|run|resume|cancel|status`.
5. **Evaluation Benchmark & Profiler (`kaiser/eval/benchmark.py`)**:
   - 10-category deterministic benchmark comparing multi-agent vs single-agent execution + real `tracemalloc`/SQLite/TF-IDF/startup profiler (`python -m kaiser --eval` / `/eval`).

---

## 3. Related Reports

- [AGENT_EVALUATION.md](AGENT_EVALUATION.md) — Real measured benchmark results
- [SECURITY_REVIEW.md](SECURITY_REVIEW.md) — Adversarial security review & mitigations
- [PERFORMANCE_REPORT.md](PERFORMANCE_REPORT.md) — Measured startup, heap, SQLite & TF-IDF profile
