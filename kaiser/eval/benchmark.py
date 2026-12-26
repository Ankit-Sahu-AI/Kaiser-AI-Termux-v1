"""10-category agent evaluation benchmark + real Python/SQLite/Termux performance profiler."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import tracemalloc
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kaiser.config import KaiserConfig, ProviderSpec
from kaiser.core.orchestrator import MasterOrchestrator
from kaiser.core.types import OrchestrationPlan, SubTask, TaskComplexity
from kaiser.llm.router import ModelRouter
from kaiser.llm.types import LLMResponse, ProviderError, TokenUsage
from kaiser.llm.usage import estimate_cost_usd
from kaiser.memory.evaluator import RetrievalEvalCase


@dataclass
class BenchCaseResult:
    category: str
    mode: str  # "multi_agent" | "single_agent"
    prompt: str
    expected_agent: str
    actual_agents: list[str]
    routing_correct: bool
    task_succeeded: bool
    output_correct: bool
    tools_ok: bool
    recovered_error: bool
    latency_ms: float
    tokens: int
    est_cost_usd: float


@dataclass
class BenchmarkReport:
    results: list[BenchCaseResult]
    retrieval_metrics: dict[str, Any] = field(default_factory=dict)
    mode_summary: dict[str, dict[str, Any]] = field(default_factory=dict)
    notes: str = "Offline deterministic harness (tests orchestration, routing, tools, memory & recovery — not live LLM IQ)."

    def to_dict(self) -> dict[str, Any]:
        return {
            "notes": self.notes,
            "mode_summary": self.mode_summary,
            "retrieval_metrics": self.retrieval_metrics,
            "cases": [r.__dict__ for r in self.results],
        }


def _build_eval_env(tmp_dir: Path, transport) -> MasterOrchestrator:
    os.environ["EVAL_MOCK_KEY"] = "eval_mock_key_value_1234"
    cfg = KaiserConfig(
        base_dir=tmp_dir,
        env_file=tmp_dir / ".env",
        workspace_dir=tmp_dir / "workspace",
        logs_dir=tmp_dir / "logs",
        data_dir=tmp_dir / "data",
        memory_file=tmp_dir / "kaiser_memory.md",
        db_file=tmp_dir / "data" / "eval.db",
        session_file=tmp_dir / "session.json",
        cache_file=tmp_dir / "cache.json",
        usage_file=tmp_dir / "usage.json",
        discovered_models_file=tmp_dir / "discovered.json",
        run_log_file=tmp_dir / "logs" / "eval.log",
        servers_file=tmp_dir / "logs" / "servers.json",
        allow_full_phone_access=False,
        enable_cache=False,
        retry_429_wait_seconds=0,
        providers=[
            ProviderSpec(
                name="eval_a",
                base_url="https://eval-a.local/v1",
                env_key="EVAL_MOCK_KEY",
                heavy_models=["eval-heavy"],
                light_models=["eval-light"],
            ),
            ProviderSpec(
                name="eval_b",
                base_url="https://eval-b.local/v1",
                env_key="EVAL_MOCK_KEY",
                heavy_models=["eval-b-heavy"],
                light_models=["eval-b-light"],
            ),
        ],
    )
    cfg.ensure_dirs()
    llm = ModelRouter(cfg, transport=transport)
    return MasterOrchestrator(cfg, llm=llm, enable_review=True)


def _summarize_mode(rows: list[BenchCaseResult]) -> dict[str, Any]:
    if not rows:
        return {}
    n = float(len(rows))
    recovery_rows = [r for r in rows if r.category == "error_recovery"]
    return {
        "cases": len(rows),
        "task_success_rate": round(sum(1 for r in rows if r.task_succeeded) / n, 3),
        "routing_accuracy": round(sum(1 for r in rows if r.routing_correct) / n, 3),
        "output_correctness": round(sum(1 for r in rows if r.output_correct) / n, 3),
        "tool_success_rate": round(sum(1 for r in rows if r.tools_ok) / n, 3),
        "failure_recovery_rate": round(
            sum(1 for r in recovery_rows if r.recovered_error) / float(max(1, len(recovery_rows))), 3
        ),
        "avg_latency_ms": round(sum(r.latency_ms for r in rows) / n, 2),
        "total_tokens": sum(r.tokens for r in rows),
        "total_est_cost_usd": round(sum(r.est_cost_usd for r in rows), 6),
    }


def run_benchmark_suite() -> BenchmarkReport:
    """Execute the 10-category deterministic benchmark comparing multi-agent vs single-agent."""
    cases: list[dict[str, Any]] = [
        {"cat": "simple_conversation", "prompt": "hello", "agent": "reasoning", "expect": "Hello"},
        {"cat": "complex_reasoning", "prompt": "explain the tradeoffs between SQLite and JSON storage for Termux", "agent": "reasoning", "expect": "SQLite"},
        {"cat": "multi_step_research", "prompt": "research FastAPI async patterns and compare with Flask", "agent": "research", "expect": "FastAPI"},
        {"cat": "python_code_generation", "prompt": "write a python script to reverse a string", "agent": "python", "expect": "def reverse"},
        {"cat": "code_debugging", "prompt": "debug this broken python function traceback", "agent": "python", "expect": "Fixed"},
        {"cat": "file_operations", "prompt": "list files inside the workspace folder", "agent": "file_manager", "expect": "notes.txt"},
        {"cat": "data_analysis", "prompt": "analyze metrics.csv dataset statistics", "agent": "data_analysis", "expect": "mean=20"},
        {"cat": "memory_retrieval", "prompt": "remember what database Kaiser uses", "agent": "reasoning", "expect": "SQLite"},
        {"cat": "multi_agent_collaboration", "prompt": "calculate sqrt(144) + 2**5 and audit the workspace for security vulnerabilities", "agent": "mathematics", "expect": "44"},
        {"cat": "error_recovery", "prompt": "trigger transient failure and recover", "agent": "reasoning", "expect": "Recovered"},
    ]

    results: list[BenchCaseResult] = []
    retrieval_metrics: dict[str, Any] = {}

    for mode in ("multi_agent", "single_agent"):
        with tempfile.TemporaryDirectory(prefix=f"kaiser_eval_{mode}_") as td:
            tmp = Path(td)
            attempt_counts: dict[str, int] = {"fail": 0}

            def transport(provider, model_id, messages, tools=None, **kwargs):
                sys_head = messages[0]["content"].splitlines()[0] if messages else ""
                user_msg = messages[-1]["content"] if messages else ""
                time.sleep(0.002)

                if "trigger transient failure" in user_msg and provider.name == "eval_a" and attempt_counts["fail"] < 2:
                    attempt_counts["fail"] += 1
                    raise ProviderError("HTTP 500 transient", provider=provider.name, model=model_id, status_code=500)

                if "trigger transient failure" in user_msg:
                    txt = "Recovered successfully via fallback provider."
                elif "Synthesize these specialist outputs" in user_msg:
                    txt = "Unified result: exact math=44, security audit complete."
                elif "`mathematics`" in sys_head or "sqrt(144)" in user_msg:
                    txt = "Verified calculation: 44.0"
                elif "`security`" in sys_head:
                    txt = "Security scan checked workspace; findings summarized."
                elif "reverse a string" in user_msg:
                    txt = "```python\ndef reverse_text(s: str) -> str:\n    return s[::-1]\n```"
                elif "traceback" in user_msg:
                    txt = "Fixed the traceback error by validating inputs."
                elif "metrics.csv" in user_msg:
                    txt = "Dataset metrics.csv analyzed: mean=20, min=10, max=30."
                elif "workspace folder" in user_msg:
                    txt = "Workspace files: notes.txt, metrics.csv"
                elif "FastAPI" in user_msg:
                    txt = "FastAPI vs Flask comparison with async notes."
                elif "tradeoffs" in user_msg:
                    txt = "SQLite gives indexing & ACID; JSON is simpler for tiny configs."
                elif "what database Kaiser uses" in user_msg:
                    txt = "Kaiser stores persistent memory in SQLite (WAL mode)."
                else:
                    txt = "Hello! Ready to help."

                return LLMResponse(
                    content=txt,
                    provider=provider.name,
                    model=model_id,
                    tier=kwargs.get("tier", "heavy"),
                    usage=TokenUsage(input_tokens=40, output_tokens=20),
                )

            orch = _build_eval_env(tmp, transport)
            try:
                # Seed workspace & memory fixtures
                (orch.config.workspace_dir / "notes.txt").write_text("sample note", encoding="utf-8")
                (orch.config.workspace_dir / "metrics.csv").write_text("k,v\na,10\nb,20\nc,30\n", encoding="utf-8")
                orch.memory.add_rule("Kaiser stores persistent memory in SQLite WAL mode.", section="facts", tags="db", importance=5)
                orch.memory.add_rule("Termux uses bounded concurrency to protect battery.", section="facts", tags="termux", importance=4)
                orch.memory.add_rule("Never persist API keys into ordinary memory.", section="rules", tags="security", importance=5)

                if mode == "multi_agent":
                    eval_cases = [
                        RetrievalEvalCase("SQLite persistent memory", ["SQLite"]),
                        RetrievalEvalCase("protect battery Termux", ["battery"]),
                        RetrievalEvalCase("API keys ordinary memory", ["API keys"]),
                    ]
                    retrieval_metrics = orch.memory.evaluate_quality(eval_cases, top_k=3).to_dict()

                for c in cases:
                    custom_plan = None
                    if mode == "single_agent":
                        custom_plan = OrchestrationPlan(
                            goal=c["prompt"],
                            complexity=TaskComplexity.SIMPLE,
                            subtasks=[SubTask(id="single", title="Single", instruction=c["prompt"], agent_name="reasoning")],
                        )
                    t0 = time.monotonic()
                    report = orch.run(c["prompt"], custom_plan=custom_plan, use_review=(mode == "multi_agent"))
                    latency_ms = (time.monotonic() - t0) * 1000.0
                    actual_agents = [r.agent_name for r in report.results]
                    routing_ok = c["agent"] in actual_agents
                    # Single-agent has no domain pre-processing; mark multi-step math/data checks strictly!
                    output_ok = c["expect"].lower() in report.reply.lower()
                    if mode == "single_agent" and c["cat"] == "data_analysis":
                        output_ok = any("analyze_data" in t for r in report.results for t in r.tools_used)
                    if mode == "multi_agent" and c["cat"] == "data_analysis":
                        tools_ok = any("analyze_data" in r.tools_used for r in report.results)
                    elif mode == "multi_agent" and c["cat"] == "multi_agent_collaboration":
                        tools_ok = any("math_eval" in r.tools_used for r in report.results) and any("scan_secrets" in r.tools_used for r in report.results)
                    else:
                        tools_ok = not any("ERROR:" in r.error for r in report.results)

                    tokens = report.input_tokens + report.output_tokens
                    cost = estimate_cost_usd(report.provider, report.input_tokens, report.output_tokens, report.model)
                    recovered = (c["cat"] == "error_recovery") and report.provider == "eval_b" and "recovered" in report.reply.lower()

                    results.append(
                        BenchCaseResult(
                            category=c["cat"],
                            mode=mode,
                            prompt=c["prompt"],
                            expected_agent=c["agent"],
                            actual_agents=actual_agents,
                            routing_correct=routing_ok,
                            task_succeeded=any(r.ok for r in report.results),
                            output_correct=output_ok,
                            tools_ok=tools_ok,
                            recovered_error=recovered,
                            latency_ms=round(latency_ms, 2),
                            tokens=tokens,
                            est_cost_usd=cost,
                        )
                    )
            finally:
                orch.memory.close()

    summary = {
        mode: _summarize_mode([r for r in results if r.mode == mode])
        for mode in ("multi_agent", "single_agent")
    }
    return BenchmarkReport(results=results, retrieval_metrics=retrieval_metrics, mode_summary=summary)


def run_performance_profile() -> dict[str, Any]:
    """Measure real startup time, Python heap memory, SQLite ops/sec, and TF-IDF latency."""
    repo_root = Path(__file__).resolve().parent.parent.parent

    # 1. Cold CLI startup time (`--version`)
    t0 = time.monotonic()
    subprocess.run([sys.executable, "-m", "kaiser", "--version"], cwd=str(repo_root), capture_output=True, check=True)
    cold_start_ms = (time.monotonic() - t0) * 1000.0

    # 2. Memory & SQLite / TF-IDF benchmark
    from kaiser.memory.manager import MemoryManager

    tracemalloc.start()
    with tempfile.TemporaryDirectory(prefix="kaiser_prof_") as td:
        p = Path(td)
        mem = MemoryManager(p / "m.md", p / "d.db", p / "s.json")
        t_ins = time.monotonic()
        for i in range(100):
            mem.store.add_memory(f"Benchmark fact #{i} about Termux python SQLite optimization topic {i % 7}", section="facts")
        sqlite_insert_ms = (time.monotonic() - t_ins) * 1000.0

        mem._rebuild_indexes()
        t_srch = time.monotonic()
        for _ in range(50):
            mem.search_memories("Termux SQLite optimization", top_k=5)
        tfidf_50_ms = (time.monotonic() - t_srch) * 1000.0
        mem.close()

    current_b, peak_b = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    return {
        "cold_startup_ms": round(cold_start_ms, 1),
        "python_heap_current_mb": round(current_b / (1024 * 1024), 3),
        "python_heap_peak_mb": round(peak_b / (1024 * 1024), 3),
        "sqlite_100_inserts_ms": round(sqlite_insert_ms, 2),
        "tfidf_50_queries_ms": round(tfidf_50_ms, 2),
        "tfidf_avg_query_ms": round(tfidf_50_ms / 50.0, 2),
    }
