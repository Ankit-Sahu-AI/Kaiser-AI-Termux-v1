"""Integration tests for RequestAnalyzer, TaskPlanner, specialist agents, MasterOrchestrator, and CLI."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from kaiser.config import KaiserConfig, ProviderSpec
from kaiser.core.analyzer import RequestAnalyzer
from kaiser.core.cancellation import CancellationToken
from kaiser.core.orchestrator import MasterOrchestrator
from kaiser.core.planner import TaskPlanner
from kaiser.core.types import TaskComplexity, TaskStatus
from kaiser.core.verifier import OutputValidator
from kaiser.core.types import AgentResult
from kaiser.llm.router import ModelRouter
from kaiser.llm.types import LLMResponse, TokenUsage


def _make_orchestrator(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transport):
    monkeypatch.setenv("TEST_KEY_A", "valid_key_a_123456")
    cfg = KaiserConfig(
        base_dir=tmp_path,
        env_file=tmp_path / ".env",
        workspace_dir=tmp_path / "workspace",
        logs_dir=tmp_path / "logs",
        data_dir=tmp_path / "data",
        memory_file=tmp_path / "kaiser_memory.md",
        db_file=tmp_path / "data" / "kaiser.db",
        session_file=tmp_path / "session.json",
        cache_file=tmp_path / "cache.json",
        usage_file=tmp_path / "usage.json",
        discovered_models_file=tmp_path / "discovered_models.json",
        run_log_file=tmp_path / "logs" / "kaiser_run.log",
        servers_file=tmp_path / "logs" / "servers.json",
        allow_full_phone_access=False,
        providers=[
            ProviderSpec(
                name="mock",
                base_url="https://mock.local/v1",
                env_key="TEST_KEY_A",
                heavy_models=["mock-heavy"],
                light_models=["mock-light"],
            )
        ],
    )
    cfg.ensure_dirs()
    llm = ModelRouter(cfg, transport=transport)
    return MasterOrchestrator(cfg, llm=llm)


def test_request_analyzer_routing() -> None:
    az = RequestAnalyzer()
    a_chat = az.analyze("hi")
    assert a_chat.complexity == TaskComplexity.SIMPLE
    assert a_chat.primary_agent == "reasoning"
    assert a_chat.tier == "light"

    assert az.analyze("calculate sqrt(256) + 12 * 3").primary_agent == "mathematics"
    assert az.analyze("audit auth.py for hardcoded secrets and vulnerabilities").primary_agent == "security"
    assert az.analyze("analyze sales.csv dataset statistics").primary_agent == "data_analysis"
    assert az.analyze("build a python script to sort logs").primary_agent == "python"
    assert az.analyze("check battery status and start server in termux").primary_agent == "automation"

    complex_req = az.analyze("research FastAPI best practices, then build the Python API and audit it for security vulnerabilities")
    assert complex_req.complexity == TaskComplexity.COMPLEX
    assert len(complex_req.candidate_agents) >= 2


def test_basic_conversation_and_restart_recovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def transport(**kwargs):
        return LLMResponse(content="Hello Ankit! Ready to help.", provider="mock", model="mock-light", tier="light", usage=TokenUsage(8, 6))

    orch = _make_orchestrator(tmp_path, monkeypatch, transport)
    report = orch.run("hello")
    assert report.reply == "Hello Ankit! Ready to help."
    assert len(report.results) == 1
    assert report.results[0].agent_name == "reasoning"
    assert orch.memory.store.list_executions(limit=5)
    orch.memory.close()

    # Simulate restart — new instance recovers conversation & execution history
    orch2 = _make_orchestrator(tmp_path, monkeypatch, transport)
    try:
        assert len(orch2.conversation) == 2
        assert orch2.conversation[0]["content"] == "hello"
        assert len(orch2.memory.store.list_executions(limit=5)) == 1
    finally:
        orch2.memory.close()


def test_multi_agent_collaboration_and_math_precompute(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen_prompts: dict[str, str] = {}

    def transport(messages, **kwargs):
        sys_header = messages[0]["content"].splitlines()[0]
        user_msg = messages[-1]["content"]
        if "`mathematics`" in sys_header:
            seen_prompts["math"] = user_msg
            return LLMResponse(content="Verified math result is 44.", provider="mock", model="mock-heavy", tier="heavy")
        if "`security`" in sys_header:
            seen_prompts["security"] = user_msg
            return LLMResponse(content="Security scan complete: no high severity issues.", provider="mock", model="mock-heavy", tier="heavy")
        if "Synthesize these specialist outputs" in user_msg:
            return LLMResponse(content="Combined: math=44, security=clean.", provider="mock", model="mock-light", tier="light")
        return LLMResponse(content="Done.", provider="mock", model="mock-heavy", tier="heavy")

    orch = _make_orchestrator(tmp_path, monkeypatch, transport)
    try:
        report = orch.run("calculate sqrt(144) + 2**5 and audit the workspace for security vulnerabilities")
        agents_ran = {r.agent_name for r in report.results}
        assert "mathematics" in agents_ran
        assert "security" in agents_ran
        # Domain pre-processing verified exact values BEFORE calling the LLM!
        assert "44" in seen_prompts["math"]
        assert "Automated static security scan" in seen_prompts["security"]
        assert "Combined: math=44" in report.reply
    finally:
        orch.memory.close()


def test_concurrent_dag_execution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    active = 0
    max_seen = 0
    lock = threading.Lock()

    def transport(messages, **kwargs):
        nonlocal active, max_seen
        user_msg = messages[-1]["content"]
        if "Synthesize these specialist outputs" in user_msg:
            return LLMResponse(content="Merged parallel outputs.", provider="mock", model="mock-light", tier="light")
        with lock:
            active += 1
            max_seen = max(max_seen, active)
        time.sleep(0.12)
        with lock:
            active -= 1
        return LLMResponse(content="Parallel task ok", provider="mock", model="mock-heavy", tier="heavy")

    orch = _make_orchestrator(tmp_path, monkeypatch, transport)
    try:
        report = orch.run("research Python 3.12 features and also analyze data metrics and compute 10 * 5")
        assert len(report.results) >= 2
        assert max_seen >= 2
    finally:
        orch.memory.close()


def test_conflict_resolution_prioritizes_security(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    orch = _make_orchestrator(tmp_path, monkeypatch, lambda **kw: LLMResponse(content="ok"))
    try:
        validator = OutputValidator(orch.config)
        r_code = AgentResult(agent_name="coding", task_id="1", status=TaskStatus.SUCCEEDED, output="Everything looks completely safe and ready.")
        r_sec = AgentResult(agent_name="security", task_id="2", status=TaskStatus.SUCCEEDED, output="HIGH severity hardcoded_google_api_key found!")
        _, conflicts = validator.validate([r_code, r_sec])
        assert conflicts
        assert r_code.confidence < 0.8
    finally:
        orch.memory.close()


def test_cancelled_orchestration_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    orch = _make_orchestrator(tmp_path, monkeypatch, lambda **kw: LLMResponse(content="should not run"))
    try:
        token = CancellationToken()
        token.cancel("Ctrl+C")
        report = orch.run("hello", cancel_token=token)
        assert report.cancelled is True
        assert "cancelled" in report.reply.lower()
    finally:
        orch.memory.close()


def test_coding_agent_ast_syntax_warning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def transport(**kwargs):
        return LLMResponse(
            content="Here is code:\n```python\ndef broken(:\n    pass\n```",
            provider="mock",
            model="mock-heavy",
            tier="heavy",
        )

    orch = _make_orchestrator(tmp_path, monkeypatch, transport)
    try:
        report = orch.run("write a python function to add numbers")
        assert any("syntax" in n.lower() for n in report.verification_notes)
    finally:
        orch.memory.close()


def test_llm_planner_json_decomposition(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def transport(**kwargs):
        return LLMResponse(
            content='{"rationale": "Research then implement", "subtasks": [{"id": "s1", "title": "Research", "agent": "research", "instruction": "Look up API", "depends_on": []}, {"id": "s2", "title": "Implement", "agent": "coding", "instruction": "Write client", "depends_on": ["s1"]}]}',
            provider="mock",
            model="mock-light",
            tier="light",
        )

    orch = _make_orchestrator(tmp_path, monkeypatch, transport)
    try:
        plan = orch.preview_plan("build an API client", use_llm=True)
        assert len(plan.subtasks) == 2
        assert plan.subtasks[1].depends_on == ["s1"]
    finally:
        orch.memory.close()


def test_cli_health_module_and_legacy_entry() -> None:
    root = Path(__file__).resolve().parent.parent
    r1 = subprocess.run([sys.executable, "-m", "kaiser", "--health"], cwd=str(root), capture_output=True, text=True, timeout=15)
    assert r1.returncode == 0
    assert "Kaiser AI v3.0.0 System Diagnostics" in r1.stdout
    assert "10 specialists" in r1.stdout

    r2 = subprocess.run([sys.executable, "main.py", "--health"], cwd=str(root / "agent"), capture_output=True, text=True, timeout=15)
    assert r2.returncode == 0
    assert "Kaiser AI v3.0.0 System Diagnostics" in r2.stdout
