# CURRENT_SYSTEM_MAP.md — Existing Kaiser AI Architecture Map

> Snapshot of the original codebase (`3f32d39`) prior to the multi-agent transformation.

---

## 1. Directory Tree (Original)

```text
Kaiser-AI-Termux-v1/
├── README.md                  # Brief v1 overview
└── agent/
    ├── README.md              # Detailed v1 Termux guide
    ├── requirements.txt       # openai, requests, python-dotenv
    ├── config.py              # Central config, provider pools, .env & secret masking
    ├── main.py                # CLI REPL + slash commands
    ├── agent_loop.py          # Monolithic Plan→Act→Observe single-agent loop
    ├── llm_client.py          # Cache, discovery, OpenAI SDK client, Gemini native REST
    ├── memory.py              # kaiser_memory.md + session.json manager
    ├── tools.py               # 14 tool functions + OpenAI function schemas
    ├── ui.py                  # ANSI terminal UI + kaiser_run.log writer
    ├── usage.py               # Daily per-provider request count tracker
    └── kaiser_memory.md       # Persistent Markdown rules/preferences/projects
```

---

## 2. Original Execution Flow

```mermaid
flowchart TD
    User["User (Termux CLI)"] --> Main["agent/main.py<br/>REPL + Slash Commands"]
    Main -->|"/key, /discover, /usage, /memory, /servers, ..."| DirectCmd["Direct Command Handlers"]
    Main -->|"Free-text task"| Agent["agent/agent_loop.py<br/>KaiserAgent.run_task()"]
    Agent --> Tier["llm_client.pick_tier()"]
    Agent --> Prompt["build_system_prompt()<br/>(loads kaiser_memory.md + access policy)"]
    Agent --> Loop["Step Loop (1..15 or 45 marathon)"]
    Loop --> LLM["agent/llm_client.py<br/>LLMClient.chat()"]
    LLM --> Cache["ResponseCache (cache.json)"]
    LLM --> Pool["Provider Cascade<br/>Gemini -> Groq -> NVIDIA -> OpenRouter"]
    Pool --> OpenAI["OpenAI-compat SDK"]
    Pool --> GeminiREST["Gemini Native REST Fallback"]
    LLM --> Usage["agent/usage.py<br/>(usage.json)"]
    Loop -->|"native_tools or json_fallback"| Exec["agent/tools.py<br/>execute_tool()"]
    Exec --> FS["File Ops (read/write/edit/list/search)"]
    Exec --> Py["run_python (subprocess 10s)"]
    Exec --> Sh["run_shell (shell=True 45s)"]
    Exec --> Srv["start_server / stop_server"]
    Exec --> Web["web_search (DDG JSON) / web_fetch"]
    Exec --> Android["manage_apps / termux_device"]
    Exec --> MemTool["save_memory -> kaiser_memory.md"]
    Loop --> Finish["_finish_turn()<br/>save session.json + auto_capture"]
    Finish --> UI["agent/ui.py<br/>print_final_reply()"]
    UI --> User
```

---

## 3. Original Module Dependencies

```text
main.py
 ├── config.py (dotenv)
 ├── ui.py ──────────────────────► config.py
 ├── usage.py ───────────────────► config.py
 ├── memory.py ──────────────────► config.py, ui.py
 ├── llm_client.py ──────────────► config.py, ui.py, usage.py, openai, requests
 ├── tools.py ───────────────────► config.py, memory.py, ui.py, requests
 └── agent_loop.py ──────────────► config.py, llm_client.py, memory.py, tools.py, ui.py
```

**Observations:**
- Tight coupling: `ui.py` is imported inside business logic (`memory.py`, `llm_client.py`, `tools.py`, `agent_loop.py`), making headless/API/test usage noisy.
- Global mutable state: `_MEMORY_REF` in `tools.py`, `DISCOVERY_ERRORS` in `llm_client.py`, `PROVIDERS` mutated in-place by `config.py`, `UI._log_block_open` class variable.
- Side effects at import time: `config.py` calls `load_dotenv()`, creates directories, and runs `load_discovered_overrides()`.

---

## 4. Original Tool Inventory (14 Tools)

| Tool | Category | Timeout | Safety Gate |
|---|---|---:|---|
| `read_file` | File | None | Safe-mode workspace check |
| `write_file` | File | None | Safe-mode + broken prefix check |
| `edit_file` | File | None | Safe-mode + broken prefix check |
| `list_dir` | File | None | Safe-mode check |
| `search_files` | File | None | Safe-mode check, 200KB cap, 40 results |
| `run_python` | Execution | 10s | None (inherits full env with secrets) |
| `run_shell` | Execution | 45s | Weak regex denylist (inherits full env) |
| `start_server` | Server | 1.2s check | None (`shell=True`) |
| `stop_server` | Server | None | None (no self-kill guard) |
| `web_search` | Web | 10s | DuckDuckGo JSON API only |
| `web_fetch` | Web | 12s | Scheme check only (no SSRF protection) |
| `manage_apps` | Android | 5–10s | Package regex on `open_app` |
| `termux_device` | Android | 8–15s | None (possible flag injection) |
| `save_memory` | Memory | None | Length check only (no secret check) |

---

## 5. Original Storage Files

| Path | Format | Purpose |
|---|---|---|
| `agent/.env` | dotenv (`chmod 600`) | API keys & `ALLOW_FULL_PHONE_ACCESS` / runtime vars |
| `agent/kaiser_memory.md` | Markdown | Rules, user preferences, completed projects |
| `agent/session.json` | JSON array | Last 24 user/assistant messages |
| `agent/cache.json` | JSON dict | Up to 300 cached prompt responses (no TTL) |
| `agent/usage.json` | JSON dict | Daily per-provider request counts |
| `agent/discovered_models.json` | JSON dict | Cached live `/models` discovery overrides |
| `agent/logs/kaiser_run.log` | Plain text | Timestamped activity/tool/error log |
| `agent/logs/servers.json` | JSON array | Tracked background server PIDs & ports |
