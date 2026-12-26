# Changelog

All notable changes to Kaiser AI are documented in this file.

## [3.0.0] — 2026-12-26

### Added — Multi-Agent Intelligence Transformation
- **Modular `kaiser` Python package** with `python -m kaiser` entry point and `pyproject.toml`.
- **Master Orchestrator** (`kaiser/core/`) with `RequestAnalyzer`, DAG `TaskPlanner`, `AgentRouter`, concurrent execution manager, `OutputValidator` & `ConflictResolver`, `ResponseSynthesizer`, cooperative `CancellationToken`, and `EventBus`.
- **10 Domain Specialist Agents** (`kaiser/agents/`) with least-privilege tool access, dedicated prompts, inter-agent `MessageBus`, and real domain pre/post-processing (`research`, `coding`, `python`, `reasoning`, `mathematics`, `web_intel`, `file_manager`, `data_analysis`, `automation`, `security`).
- **Multi-Tier Memory Engine** (`kaiser/memory/`): SQLite persistent storage (`data/kaiser.db`), pure-Python TF-IDF semantic search, knowledge base indexing, near-duplicate suppression, secret redaction before storage, rolling session summarization, full CRUD (`/memory search|add|edit|delete|kb|reset`), execution history, and non-destructive `agent/kaiser_memory.md` import/sync.
- **Hardened Tool Ecosystem** (`kaiser/tools/`): 22 schema-validated, permission-gated tools with timeouts and confirmations, adding `math_eval`, `analyze_data`, `scan_secrets`, `file_info`, `delete_file`, `list_servers`, `http_request`, and `search_memory`.
- **Zero-Dependency LLM Layer** (`kaiser/llm/`): pure-stdlib OpenAI-compatible HTTP + SSE streaming, Gemini native REST fallback, Anthropic Messages adapter, custom/local endpoint support, per-agent model overrides, TTL response cache, context-window trimmer, and token/cost/latency `UsageTracker`.
- **System Diagnostics & CLI** (`kaiser/cli/`): `/agents`, `/tools`, `/plan`, `/tasks`, `/history`, `/health` (`--health`), `/stream`, `--once`, `--safe`, `NO_COLOR` auto-detection.
- **Termux Helpers** (`kaiser/termux.py`): environment probe, mobile concurrency cap, safe wake-lock context manager.
- **Documentation & Hygiene**: `ARCHITECTURE_AUDIT.md`, `CURRENT_SYSTEM_MAP.md`, `IMPROVEMENT_ROADMAP.md`, `docs/ARCHITECTURE.md`, `docs/TERMUX_GUIDE.md`, `.gitignore`, `.env.example`, root `requirements.txt`.
- **Automated Test Suite** (`tests/`): 31 unit & integration tests covering routing, collaboration, concurrency, memory, tools, security, failures, rate limits, cancellation, and recovery.

### Fixed & Hardened
- Fixed subprocess secret leakage by scrubbing API keys from `run_python`, `run_shell`, and `start_server` environments.
- Fixed system-path prefix bug (`/etcetera` falsely matching `/etc`) using `Path.is_relative_to()`.
- Added SSRF guards blocking cloud metadata endpoints (`169.254.169.254`, `metadata.google.internal`) and non-HTTP schemes in `web_fetch`.
- Hardened shell risk classification (`safe` / `destructive` / `blocked`) and extended it to `start_server(command=...)`.
- Added PID/process-group self-kill guard in `stop_server`.
- Fixed `mask_secrets()` to redact common API key patterns (Google, Groq, NVIDIA, OpenRouter, Anthropic, OpenAI, GitHub) in addition to loaded env values.
- Fixed `pick_tier()` substring bugs (`"hi"` matching `"this"`, `"ok"` matching `"token"`) with word-boundary regexes.
- Fixed `auto_capture_from_turn()` polluting memory with `"continue"`/`"ok"` and hallucinated dotted tool names.
- Fixed `json_fallback` history serialization using `json.dumps()` instead of Python `str()`.
- Fixed Termux:API CLI flag injection for leading-dash text inputs.

### Preserved
- Backward-compatible `agent/main.py` launcher delegating to `kaiser.cli.app.main()`.
- Original `agent/kaiser_memory.md` preserved verbatim and imported non-destructively into SQLite.
- Git backup checkpoint branch `backup/v1-original` and tag `v1.0-original`.
