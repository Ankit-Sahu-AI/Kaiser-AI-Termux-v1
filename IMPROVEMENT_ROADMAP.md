# IMPROVEMENT_ROADMAP.md — Kaiser AI Multi-Agent Transformation Plan

> Transformation from single-agent Termux CLI (`v1 / v2.2`) into **Kaiser AI v3.0 — Autonomous Multi-Agent Intelligence System**.

---

## 1. Target Architecture Overview

```text
Kaiser-AI-Termux-v1/
├── kaiser/                           # Clean modular Python package
│   ├── __init__.py                   # Version & public exports
│   ├── __main__.py                   # `python -m kaiser` entry point
│   ├── config.py                     # Typed dataclass config, env loader, secret masking
│   ├── logging_setup.py              # Structured rotating logger with secret redaction
│   ├── core/                         # Orchestrator & execution engine
│   │   ├── types.py                  # Shared dataclasses (Task, SubTask, AgentResult, Plan, Event)
│   │   ├── events.py                 # Event bus / observer hooks (decouples core from UI)
│   │   ├── cancellation.py           # Cooperative CancellationToken & timeout helpers
│   │   ├── analyzer.py               # RequestAnalyzer (intent, complexity, keywords, domains)
│   │   ├── planner.py                # TaskPlanner (DAG decomposition, dependencies, limits)
│   │   ├── router.py                 # AgentRouter (specialist selection & tier routing)
│   │   ├── verifier.py               # OutputValidator & ConflictResolver / Reflection
│   │   ├── synthesizer.py            # ResponseSynthesizer (coherent multi-agent merge)
│   │   ├── orchestrator.py           # MasterOrchestrator (concurrent DAG execution, retries)
│   │   └── history.py                # Persistent execution history (SQLite)
│   ├── agents/                       # Hierarchical specialist agents
│   │   ├── base.py                   # BaseAgent abstract contract, context & tool loop
│   │   ├── registry.py               # AgentRegistry (registration, lookup, personalities)
│   │   ├── message_bus.py            # Shared inter-agent communication channel
│   │   └── specialists.py            # 10 domain-specific specialist agents
│   ├── llm/                          # Provider-independent LLM layer
│   │   ├── types.py                  # LLMRequest, LLMResponse, TokenUsage, StreamChunk
│   │   ├── cache.py                  # TTL response cache (atomic writes, opt-in)
│   │   ├── usage.py                  # Token, latency, cost, error & per-agent usage tracker
│   │   ├── discovery.py              # Live free-model auto-discovery & ranking
│   │   ├── providers.py              # OpenAI-compat (stdlib + SDK), Gemini REST, Anthropic, Ollama
│   │   ├── context.py                # Context-window estimator & sliding-window trimmer
│   │   └── router.py                 # ModelRouter (fallback, rate-limit, retry, streaming, per-agent)
│   ├── memory/                       # Multi-tier memory & knowledge engine
│   │   ├── sanitizer.py              # Secret/credential detector & redactor (never store secrets)
│   │   ├── embeddings.py             # Lightweight pure-Python TF-IDF cosine vector index
│   │   ├── store.py                  # SQLite persistent memory (facts, rules, sessions, KB, history)
│   │   └── manager.py                # Unified MemoryManager (CRUD, semantic search, summarization, md sync)
│   ├── tools/                        # Modular permission-gated tool ecosystem
│   │   ├── security.py               # Shell risk classifier, path guard, SSRF guard, env scrubber
│   │   ├── registry.py               # ToolSpec, ToolResult, ToolRegistry, schema validation
│   │   ├── file_tools.py             # read, write, edit, list, search, delete (confirm), file_info
│   │   ├── exec_tools.py             # run_python, run_shell, start_server, stop_server, list_servers
│   │   ├── web_tools.py              # web_search (DDG JSON + HTML fallback), web_fetch (SSRF-safe)
│   │   ├── data_tools.py             # analyze_data (CSV/JSON stats), math_eval (safe AST evaluator)
│   │   ├── android_tools.py          # manage_apps, termux_device (flag-safe, graceful fallbacks)
│   │   └── memory_tools.py           # save_memory, search_memory
│   ├── ui/                           # Mobile-friendly CLI UI
│   │   └── terminal.py               # ANSI renderer, streaming writer, NO_COLOR, diagnostics formatting
│   ├── cli/                          # Command-line interface
│   │   ├── app.py                    # Interactive REPL + slash command dispatcher
│   │   └── diagnostics.py            # Health checks, Termux environment probe, benchmarks
│   └── termux.py                     # Termux wake-lock, device probe, low-memory helpers
├── agent/                            # Backward-compatible legacy location
│   ├── main.py                       # Delegates to kaiser.cli.app.main()
│   ├── kaiser_memory.md              # Original memory file preserved intact!
│   └── requirements.txt              # Updated requirements reference
├── docs/                             # Detailed architecture & Termux guides
├── tests/                            # Unit + integration tests (pytest / unittest)
├── pyproject.toml                    # Packaging & optional dependency groups
├── requirements.txt                  # Lightweight root requirements
├── .env.example                      # Safe template for all supported env vars
├── .gitignore                        # Protects secrets, caches, logs, DBs, workspace
└── CHANGELOG.md                      # Version history
```

---

## 2. Specialist Agents (10 Domain Specialists)

Each specialist has dedicated system instructions, least-privilege tool access, configurable model/tier/personality, domain pre/post-processing (not mere LLM renaming!), and independent testability:

| Agent | Responsibility | Allowed Tools | Domain Value-Add |
|---|---|---|---|
| `research` | Multi-source factual research & synthesis | `web_search`, `web_fetch`, `search_memory`, `save_memory` | Source tracking, structured citation summary |
| `coding` | Software architecture, coding, debugging, refactoring | `read_file`, `write_file`, `edit_file`, `list_dir`, `search_files`, `run_python`, `run_shell` | Code quality checks & AST syntax validation on Python edits |
| `python` | Rapid Python scripting, prototyping, debugging | `run_python`, `read_file`, `write_file`, `edit_file` | Pre-exec AST check, stdout/stderr error extraction |
| `reasoning` | Deep logical deduction, planning, tradeoffs | `search_memory` | Step-by-step verification structure & assumption checks |
| `mathematics` | Exact math, algebra, statistics, proofs | `math_eval`, `run_python` | Safe AST symbolic/numeric calculation before prose |
| `web_intel` | Web scraping, API lookup, docs extraction | `web_search`, `web_fetch`, `http_request` | SSRF-safe fetching, clean text extraction, metadata |
| `file_manager` | Organizing, searching, inspecting, safe file ops | `read_file`, `write_file`, `edit_file`, `list_dir`, `search_files`, `file_info`, `delete_file` | Workspace hygiene, safe deletion confirmation |
| `data_analysis` | CSV/JSON inspection, stats, summaries, reports | `analyze_data`, `read_file`, `run_python`, `write_file` | Automatic schema/null/numeric profiling via pure Python |
| `automation` | Shell automation, servers, Termux Android control | `run_shell`, `start_server`, `stop_server`, `list_servers`, `manage_apps`, `termux_device` | Risk classification, Android/Termux fallbacks |
| `security` | Code audit, secret detection, threat analysis | `read_file`, `search_files`, `list_dir`, `scan_secrets` | Static regex + AST security scanner (eval/exec/secrets/shell) |

---

## 3. Execution Phases

1. **Phase A — Audit & Checkpoint:** Save audit docs & create git checkpoint branch `backup/v1-original`.
2. **Phase B — Core Foundation:** Config, logging, cancellation, events, shared types, Termux helpers.
3. **Phase C — LLM Intelligence Layer:** Provider-independent abstraction (stdlib HTTP + optional OpenAI SDK), streaming, TTL cache, token/cost usage tracker, context budgeting, model router, live discovery.
4. **Phase D — Memory & Knowledge Engine:** Secret sanitizer, SQLite persistent store, pure-Python TF-IDF semantic retrieval, knowledge indexing, summarization, deduplication, full CRUD, non-destructive `kaiser_memory.md` migration/sync.
5. **Phase E — Tool-Calling Framework:** Security guards (shell classifier, path segment guard, SSRF guard, env scrubber), `ToolRegistry` with input/output schemas, permissions, timeouts, confirmation callbacks, plus new `math_eval`, `analyze_data`, `scan_secrets`, `file_info`, `delete_file`, `list_servers`, `http_request`, `search_memory`.
6. **Phase F — Agents & Master Orchestrator:** BaseAgent, AgentRegistry, MessageBus, 10 real specialists, RequestAnalyzer, TaskPlanner (DAG), AgentRouter, OutputValidator/ConflictResolver, ResponseSynthesizer, concurrent ExecutionManager with retries/timeouts/cancellation, execution history DB.
7. **Phase G — CLI & Diagnostics:** Enhanced REPL with `/agents`, `/tools`, `/plan`, `/tasks`, `/history`, `/health` (`/diagnostics`), `/memory search|add|edit|delete|export|reset`, `/stream`, `/usage`, `/discover`, `/key`, `/access`, `/marathon`, `/auto|/heavy|/light`, `/servers`, `/stopservers`, `/logs`, `/status`, `/clear`, `/help`.
8. **Phase H — Testing & Verification:** Comprehensive unit + integration tests covering all 14 required test areas (conversation, routing, collaboration, decomposition, memory persistence & retrieval, tools, invalid inputs, API failures, rate limits, interruption, concurrency, Termux compatibility, restart/recovery, security).
9. **Phase I — Documentation & Polish:** Root `README.md`, `docs/`, `CHANGELOG.md`, `.env.example`, `.gitignore`, `pyproject.toml`, `requirements.txt`, final summary.

---

## 4. Migration Risks & Mitigations

| Risk | Mitigation |
|---|---|
| Breaking existing `python agent/main.py` users | Keep `agent/main.py` as a clean launcher delegating to `kaiser.cli.app.main()` |
| Losing existing `agent/kaiser_memory.md` entries | Never delete or overwrite `agent/kaiser_memory.md`; import entries non-destructively into SQLite and keep Markdown synced |
| Missing optional packages on Termux | Pure-Python stdlib fallbacks for HTTP, `.env`, embeddings (TF-IDF), SQLite (`sqlite3` built-in), CSV/JSON analysis |
| Over-calling LLMs for simple prompts | Fast-path in `RequestAnalyzer` routes simple greetings/one-shot Q&A directly without decomposition overhead |
| Battery/RAM strain on Android | Bounded thread pool (default max 3 workers), lazy imports, lightweight SQLite, no background daemons unless explicitly started |
