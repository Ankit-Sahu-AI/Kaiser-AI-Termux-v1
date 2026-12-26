# ⚡ Kaiser AI v3.0 — Autonomous Multi-Agent Intelligence System

> **A modular, zero-dependency, Termux-optimized multi-agent AI orchestrator built for Android smartphones and Linux.**

Kaiser AI v3.0 transforms the original single-agent Termux assistant into a hierarchical multi-agent system with **10 domain specialist agents**, **22 security-gated tools**, **SQLite + TF-IDF semantic memory**, **provider-independent LLM routing** (zero mandatory third-party packages!), **concurrent DAG execution**, **output validation & conflict resolution**, and **full Termux/Android optimization**.

---

## 🏗️ Architecture

```mermaid
flowchart TD
    User["User (Termux / Linux CLI)"] --> CLI["kaiser/cli/app.py<br/>Interactive REPL & Streaming UI"]
    CLI --> Orch["kaiser/core/orchestrator.py<br/>Master Orchestrator"]

    subgraph Core["Orchestration Pipeline"]
        Orch --> Analyzer["RequestAnalyzer<br/>(intent, domain, complexity)"]
        Analyzer --> Planner["TaskPlanner<br/>(fast-path or multi-agent DAG)"]
        Planner --> Router["AgentRouter<br/>(specialist selection)"]
        Router --> Exec["Concurrent DAG Runner<br/>(bounded workers, retries, cancel)"]
        Exec --> Verifier["OutputValidator & ConflictResolver"]
        Verifier --> Synth["ResponseSynthesizer"]
    end

    subgraph Agents["10 Specialist Agents"]
        A1["research"] & A2["coding"] & A3["python"] & A4["reasoning"] & A5["mathematics"]
        A6["web_intel"] & A7["file_manager"] & A8["data_analysis"] & A9["automation"] & A10["security"]
    end

    Exec --> Agents
    Agents <--> Bus["MessageBus<br/>(inter-agent context)"]
    Agents <--> Mem["MemoryManager<br/>(SQLite + TF-IDF + kaiser_memory.md)"]
    Agents <--> Tools["ToolRegistry (22 Tools)<br/>(schemas, permissions, timeouts, security guards)"]
    Agents <--> LLM["ModelRouter<br/>(Gemini / Groq / NVIDIA / OpenRouter / Anthropic / OpenAI / Custom)"]
```

---

## ✨ What's New in v3.0

- **Hierarchical Multi-Agent Orchestration**: `RequestAnalyzer` → `TaskPlanner` (DAG) → `AgentRouter` → Concurrent Execution Manager → `OutputValidator` / `ConflictResolver` → `ResponseSynthesizer`.
- **10 Domain Specialist Agents** with real domain pre/post-processing (not mere renamed LLM prompts):
  - `mathematics` pre-computes verified values with safe AST `math_eval`
  - `coding` & `python` validate generated Python code blocks with `ast.parse`
  - `data_analysis` auto-profiles referenced CSV/JSON datasets
  - `security` auto-runs static secret & AST vulnerability scans
  - `web_intel` pre-validates URLs for SSRF safety
  - `automation` pre-classifies shell command risk levels
- **Zero-Dependency Core**: Runs on **pure Python 3.10+ stdlib** (`urllib`, `sqlite3`, `ast`, `csv`, `json`, `concurrent.futures`). `openai`, `requests`, and `python-dotenv` are completely optional!
- **Multi-Tier Persistent Memory**: SQLite (`data/kaiser.db`) + pure-Python TF-IDF semantic search + knowledge indexing + deduplication + secret redaction + rolling session summarization + non-destructive `agent/kaiser_memory.md` sync.
- **Security-Hardened Tool Framework**: 22 typed, schema-validated, permission-gated tools with scrubbed subprocess environments (API keys never leak to `run_python`/`run_shell`), segment-safe path protection, shell risk classifier, SSRF guard, and confirmation prompts for destructive operations.
- **Provider-Independent LLM Layer**: OpenAI-compatible HTTP + SSE streaming, Gemini native REST fallback, Anthropic Messages API, custom/local endpoints (Ollama/vLLM), per-agent model overrides, TTL response cache, context-window trimming, token/cost/latency tracking, and live `/discover` free-model auto-discovery.
- **Termux & Android Optimization**: Bounded concurrency on Termux (max 2 parallel workers), wake-lock context manager, `NO_COLOR` support, graceful fallbacks when Termux:API/ADB aren't installed, and `python -m kaiser --health` diagnostics.

---

## 🤖 Specialist Agent Capability Matrix

| Agent | Role | Allowed Tools | Tier |
|---|---|---|---|
| `research` | Research & Synthesis | `web_search`, `web_fetch`, `search_memory`, `save_memory` | heavy |
| `coding` | Software Engineering | `read_file`, `write_file`, `edit_file`, `list_dir`, `search_files`, `run_python`, `run_shell`, `search_memory`, `save_memory` | heavy |
| `python` | Python Scripting & Debugging | `run_python`, `read_file`, `write_file`, `edit_file`, `math_eval` | heavy |
| `reasoning` | Logic, Planning & General Chat | `search_memory`, `save_memory` | heavy |
| `mathematics` | Exact Math & Quantitative | `math_eval`, `run_python` | heavy |
| `web_intel` | Web Fetching & API Inspection | `web_search`, `web_fetch`, `http_request` | heavy |
| `file_manager` | Safe Workspace File Ops | `read_file`, `write_file`, `edit_file`, `list_dir`, `search_files`, `file_info`, `delete_file` | light |
| `data_analysis` | CSV/JSON Profiling & Stats | `analyze_data`, `read_file`, `run_python`, `write_file`, `math_eval` | heavy |
| `automation` | Shell, Servers & Android | `run_shell`, `start_server`, `stop_server`, `list_servers`, `manage_apps`, `termux_device`, `http_request` | heavy |
| `security` | Static Audit & Secret Scanning | `read_file`, `search_files`, `list_dir`, `scan_secrets` | heavy |

---

## 🚀 Quick Start

### Android Termux (Recommended)

```bash
pkg update && pkg install python git -y
git clone https://github.com/Ankit-Sahu-AI/Kaiser-AI-Termux-v1.git
cd Kaiser-AI-Termux-v1

# Copy env template (optional — or use /key inside Kaiser for hidden input)
cp .env.example .env

# Run immediately with ZERO extra pip installs!
python -m kaiser

# Backward-compatible legacy launch also works:
cd agent && python main.py
```

Optional packages for enhanced HTTP pooling / OpenAI SDK ergonomics:
```bash
pip install -r requirements.txt
```

See [docs/TERMUX_GUIDE.md](docs/TERMUX_GUIDE.md) for Termux:API, storage permissions, Wireless ADB, and battery tuning.

### Diagnostics & Non-Interactive Mode

```bash
python -m kaiser --health          # Probe Termux, deps, memory DB, cache, providers
python -m kaiser --safe            # Start in Safe Workspace Mode
python -m kaiser --once "hello"    # Run a single task and exit
```

---

## 🎮 Interactive Commands

| Command | Description |
|---|---|
| `/agents` | List all 10 specialist agents and their allowed tools |
| `/tools` | List all 22 tools, permissions, timeouts & confirmation gates |
| `/plan <task>` | Preview request analysis and multi-agent DAG plan |
| `/tasks` | Show last executed orchestration plan and statuses |
| `/history` | View recent execution history from SQLite |
| `/health` (`/diagnostics`) | Run environment, Termux, DB, and cache diagnostics |
| `/memory` | List stored memories |
| `/memory search <q>` | Semantic TF-IDF search over memories & knowledge base |
| `/memory add <rule>` | Save an approved persistent rule (secrets auto-redacted) |
| `/memory edit <id> <text>` | Update an existing memory entry |
| `/memory delete <id>` | Delete a memory entry by ID |
| `/memory kb <file>` | Index a text/markdown file into the knowledge base |
| `/memory reset` | Reset memory DB & template |
| `/discover` | Auto-discover live free chat models from providers |
| `/key` | Hidden screenshot-safe API key setup (`chmod 600`) |
| `/usage` | Per-provider & per-agent requests, tokens, latency, errors & est. cost |
| `/servers` / `/stopservers` | List or stop managed background web servers |
| `/stream` | Toggle SSE streaming output |
| `/marathon` | Toggle deep-build mode (45 max steps) |
| `/auto` \| `/heavy` \| `/light` | Control model tier routing |
| `/access` | Toggle Full Phone Access ↔ Safe Workspace Mode |
| `/logs` | Toggle live background activity panel |
| `/status` / `/clear` / `/help` | Status banner, clear session, help |

---

## 🔐 Environment Configuration

See [`.env.example`](.env.example) for the complete list of supported variables:
- **Free-tier Providers**: `GEMINI_API_KEY`, `GROQ_API_KEY`, `NVIDIA_API_KEY`, `OPENROUTER_API_KEY`
- **Optional Paid/Local Providers**: `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `CUSTOM_LLM_BASE_URL`, `CUSTOM_LLM_API_KEY`, `CUSTOM_LLM_MODEL`
- **Per-Agent Model Overrides**: `KAISER_MODEL_CODING=groq/llama-3.3-70b-versatile`, `KAISER_MODEL_MATHEMATICS=gemini/gemini-2.5-flash`, etc.
- **Safety & Runtime**: `ALLOW_FULL_PHONE_ACCESS`, `CONFIRM_DESTRUCTIVE_TOOLS`, `MAX_CONCURRENT_AGENTS`, `CACHE_TTL_SECONDS`, `KAISER_LANGUAGE` (`hinglish` | `english` | `hindi`)

---

## 🧪 Testing

```bash
pip install pytest   # if not installed
pytest -v
```

31 automated unit & integration tests cover configuration, secret redaction, LLM fallback, rate-limit retry, daily quota skipping, TTL caching, context trimming, SQLite memory persistence, semantic search, deduplication, tool permissions, SSRF/shell/path security guards, math/data/security tools, server lifecycle, DAG concurrency, conflict resolution, cancellation, AST verification, and CLI health checks.

---

## 📚 Documentation

- [ARCHITECTURE_AUDIT.md](ARCHITECTURE_AUDIT.md) — Complete audit of the original repository
- [CURRENT_SYSTEM_MAP.md](CURRENT_SYSTEM_MAP.md) — Map of the original v1 architecture
- [IMPROVEMENT_ROADMAP.md](IMPROVEMENT_ROADMAP.md) — Transformation design and risk mitigations
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Deep technical guide to Kaiser AI v3.0
- [docs/TERMUX_GUIDE.md](docs/TERMUX_GUIDE.md) — Android Termux setup & optimization guide
- [CHANGELOG.md](CHANGELOG.md) — Release notes

---

## 📄 License

MIT License — Built for the Termux & open-source AI community by **Ankit Sahu**.