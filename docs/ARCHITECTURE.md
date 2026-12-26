# Kaiser AI v3.1 — Technical Architecture Guide

## 1. Design Principles

1. **Zero Mandatory Dependencies**: Every core subsystem (`llm`, `memory`, `tools`, `agents`, `core`, `mcp`, `eval`, `cli`) runs on Python 3.10+ standard library so Termux users can launch immediately with minimal RAM and install time.
2. **Coordinate Quality Over Agent Count**: Simple greetings and quick Q&A bypass planning overhead via `RequestAnalyzer` fast-path. Multi-agent DAGs and the `ReviewCoordinator` engage selectively for complex multi-domain workflows.
3. **Least Privilege & Defense in Depth**: Every specialist receives only the tools required for its role. Tool execution validates schemas, enforces timeouts, locks shared file paths, scrubs API keys from subprocess environments, blocks SSRF (including redirect hops) and unsafe shell commands, wraps external outputs as `<untrusted_tool_output>`, and requires confirmation for destructive or external MCP operations.
4. **Side-Effect Safety & Resumability**: Retries and task resumes never blindly re-run non-idempotent side-effect tools (`write_file`, `run_shell`, `start_server`, MCP calls, etc.).
5. **Decoupled Core & Event-Driven UI**: Core logic never imports terminal UI code. All progress, tool calls, agent transitions, and stream chunks flow through `EventBus`.

## 2. Multi-Agent Execution Sequence

```mermaid
sequenceDiagram
    participant U as User / CLI
    participant O as MasterOrchestrator
    participant A as RequestAnalyzer
    participant P as TaskPlanner
    participant M as MessageBus & Memory
    participant S1 as Specialist Phase 0
    participant S2 as Specialist Phase 1/2
    participant V as OutputValidator
    participant Syn as ResponseSynthesizer

    U->>O: run(user_input)
    O->>A: analyze(user_input)
    A-->>O: RequestAnalysis (intent, complexity, candidates, tier)
    O->>P: plan(analysis)
    P-->>O: OrchestrationPlan (DAG subtasks + dependencies)
    O->>S1: execute ready tasks (concurrent if >= 2)
    S1->>M: read relevant memory / publish findings
    S1-->>O: AgentResult[]
    O->>S2: execute dependent tasks with dependency_outputs
    S2->>M: read peer notes / execute allowed tools
    S2-->>O: AgentResult[]
    O->>V: validate(results) & resolve conflicts
    V-->>O: verification_notes, conflicts
    O->>Syn: synthesize(goal, results, notes, conflicts)
    Syn-->>O: Unified final response
    O->>M: save session & record execution history
    O-->>U: ExecutionReport
```

## 3. Memory Tiers

| Tier | Storage | Purpose |
|---|---|---|
| Working / Turn Context | In-memory (`AgentContext`) | Current DAG dependency outputs & `MessageBus` peer notes |
| Short-Term Session | SQLite `session_messages` + `session.json` | Recent conversation turns across restarts |
| Rolling Summary | SQLite `session_summaries` | Extractive summary of older evicted session turns |
| Long-Term Approved Memory | SQLite `memories` + `kaiser_memory.md` | Rules, preferences, facts, project milestones (deduplicated & secret-redacted) |
| Knowledge Base | SQLite `knowledge` + TF-IDF index | Chunked reference files indexed via `/memory kb <file>` |
| Execution History | SQLite `execution_history` | Run telemetry (agents, tools, tokens, latency, status) |

## 4. Provider-Independent LLM Layer

- **Adapters (`kaiser/llm/providers.py`)**:
  - OpenAI-compatible HTTP + SSE streaming (`gemini`, `groq`, `nvidia`, `openrouter`, `openai`, `custom`)
  - Gemini native `v1beta/models/{id}:generateContent` fallback on connection drops
  - Anthropic Messages API adapter
- **Router (`kaiser/llm/router.py`)**:
  - Per-agent override (`KAISER_MODEL_<AGENT>=provider/model`)
  - Heavy ↔ Light cascading across configured providers
  - Cooldowns per `(provider, model)` + 1-hour provider block on daily quota exhaustion
  - Automatic 429 retry and 404 live model discovery refresh
  - Word-boundary `pick_tier()` cost-aware routing
  - Context trimming (`kaiser/llm/context.py`) & TTL caching (`kaiser/llm/cache.py`)

## 5. Security Controls

- **Environment Scrubbing**: `KaiserConfig.scrubbed_subprocess_env()` strips all API keys and secret-like env vars before `run_python`, `run_shell`, and `start_server`.
- **Shell Risk Classifier**: Classifies commands into `safe`, `destructive` (confirmation required), or `blocked` (never executed).
- **Path Guard**: `Path.is_relative_to()` enforces strict workspace confinement in safe mode and exact directory-segment blocking for system paths.
- **SSRF Guard**: Rejects non-HTTP schemes, cloud metadata IPs/hosts, link-local addresses, and caps fetched bytes to 512 KB.
- **Memory Sanitizer**: Redacts API keys, JWTs, private keys, and password assignments before writing to SQLite or Markdown.
- **Safe Math Evaluator**: AST whitelist evaluator (never calls Python `eval()`).
- **PID Self-Kill Guard**: `stop_server` refuses to signal Kaiser's own PID or process group.
