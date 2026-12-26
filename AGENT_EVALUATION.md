# AGENT_EVALUATION.md — Kaiser AI v3.1 Measured Benchmark Results

> **Command executed:** `python3 -m kaiser --eval`  
> **Date:** 2026-12-26  
> **Harness:** Offline deterministic mock-provider suite (`kaiser/eval/benchmark.py`)

> [!IMPORTANT]
> These measurements test **real orchestration, routing, tool execution, side-effect tracking, error recovery, memory retrieval, and synthesis pipelines**. They do **not** represent live third-party LLM reasoning IQ, which requires user API keys and live provider calls.

---

## 1. Multi-Agent vs Single-Agent Comparison (10 Categories)

| Metric | Multi-Agent (`MasterOrchestrator`) | Single-Agent Baseline (`reasoning` only) |
|---|---:|---:|
| Cases Evaluated | 10 | 10 |
| Task Success Rate | **1.000 (10/10)** | 1.000 (10/10) |
| Routing Accuracy | **1.000 (10/10)** | 0.400 (4/10) |
| Output Correctness | **1.000 (10/10)** | 0.900 (9/10) |
| Tool Execution Success | **1.000 (10/10)** | 1.000 (10/10) |
| Failure Recovery Rate | **1.000 (1/1)** | 1.000 (1/1) |
| Avg Latency (offline mock) | 8.64 ms | 5.92 ms |
| Total Tokens (mock accounting) | 720 | 600 |
| Estimated Cost (free-tier mock) | \$0.0000 | \$0.0000 |

### Real Improvement Caught by the Benchmark
- **Before fix:** `multi_agent` scored `routing_accuracy = 0.9` because `"explain the tradeoffs between SQLite and JSON storage for Termux"` was routed to `automation` (1 keyword hit: `termux`) instead of `reasoning` (2 keyword hits: `explain`, `tradeoffs`).
- **After fix** in `kaiser/core/analyzer.py`: `multi_agent` scored **`1.0` (10/10)** routing accuracy.

### Tradeoff Observation
Multi-agent orchestration used **20% more mock tokens (720 vs 600)** and **+2.72 ms local overhead** because the multi-agent collaboration case spawned parallel specialists (`mathematics`, `file_manager`, `security`) plus synthesis. Simple greetings (`hello`) took the single-agent fast-path with zero overhead.

---

## 2. Categories Tested

1. `simple_conversation` — routed to `reasoning` (light fast-path)
2. `complex_reasoning` — routed to `reasoning` (fixed!)
3. `multi_step_research` — routed to `research`
4. `python_code_generation` — routed to `python` (AST validated)
5. `code_debugging` — routed to `python`
6. `file_operations` — routed to `file_manager`
7. `data_analysis` — routed to `data_analysis` (auto-runs `analyze_data` on `metrics.csv`; single-agent missed this tool!)
8. `memory_retrieval` — routed to `reasoning` with memory context
9. `multi_agent_collaboration` — parallel `mathematics` (`math_eval`) + `file_manager` + `security` (`scan_secrets`) + synthesis
10. `error_recovery` — transient HTTP 500 on `eval_a` recovered cleanly via fallback provider `eval_b`

---

## 3. Retrieval Quality Evaluation (`kaiser/memory/evaluator.py`)

Measured on 3 seeded queries (`top_k=3`):
- **Hit@3:** `1.000` (100%)
- **Precision@3:** `0.500` (expected since only 1-2 relevant memories existed per query inside a 3-result window)
- **MRR (Mean Reciprocal Rank):** `1.000` (correct memory ranked #1 for every query)

---

## 4. Untested Live Criteria
Live LLM provider quality (Gemini, Groq, NVIDIA, OpenRouter, Anthropic), real-world web search relevance, and live multi-turn user satisfaction require active API keys and remain unmeasured here.
