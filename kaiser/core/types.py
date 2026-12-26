"""Shared typed data contracts across the Kaiser AI multi-agent system."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class TaskComplexity(str, Enum):
    SIMPLE = "simple"        # Direct single-agent response (no planner overhead)
    MODERATE = "moderate"    # Single specialist agent with targeted tools
    COMPLEX = "complex"      # Multi-step or multi-agent DAG execution


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


@dataclass
class RequestAnalysis:
    """Output of RequestAnalyzer for an incoming user request."""

    raw_input: str
    normalized: str
    intent: str
    complexity: TaskComplexity
    primary_agent: str
    candidate_agents: list[str]
    tier: str  # "light" | "heavy"
    requires_tools: bool
    is_continuation: bool = False
    keywords: list[str] = field(default_factory=list)
    confidence: float = 0.7


@dataclass
class SubTask:
    """A single node in an OrchestrationPlan DAG."""

    id: str = field(default_factory=lambda: f"t_{uuid.uuid4().hex[:6]}")
    title: str = ""
    instruction: str = ""
    agent_name: str = "reasoning"
    depends_on: list[str] = field(default_factory=list)
    tier: str = "heavy"
    max_retries: int = 1
    timeout_seconds: int = 90
    status: TaskStatus = TaskStatus.PENDING
    requires_verification: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "agent": self.agent_name,
            "depends_on": list(self.depends_on),
            "tier": self.tier,
            "status": self.status.value,
        }


@dataclass
class OrchestrationPlan:
    """Ordered DAG of subtasks created by TaskPlanner."""

    goal: str
    complexity: TaskComplexity
    subtasks: list[SubTask]
    rationale: str = ""
    plan_id: str = field(default_factory=lambda: f"plan_{uuid.uuid4().hex[:8]}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "goal": self.goal,
            "complexity": self.complexity.value,
            "rationale": self.rationale,
            "subtasks": [t.to_dict() for t in self.subtasks],
        }


@dataclass
class AgentResult:
    """Standardized output contract returned by every specialist agent."""

    agent_name: str
    task_id: str
    status: TaskStatus
    output: str
    provider: str = ""
    model: str = ""
    tier: str = "heavy"
    elapsed_seconds: float = 0.0
    tools_used: list[str] = field(default_factory=list)
    artifacts: list[str] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    confidence: float = 0.8
    error: str = ""
    warnings: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == TaskStatus.SUCCEEDED

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_name": self.agent_name,
            "task_id": self.task_id,
            "status": self.status.value,
            "output_preview": self.output[:240],
            "provider": self.provider,
            "model": self.model,
            "tier": self.tier,
            "elapsed_seconds": round(self.elapsed_seconds, 3),
            "tools_used": list(self.tools_used),
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "confidence": self.confidence,
            "error": self.error,
            "warnings": list(self.warnings),
        }


@dataclass
class ExecutionReport:
    """Complete record of one orchestrated request returned to the interface."""

    request: str
    reply: str
    plan: OrchestrationPlan
    results: list[AgentResult]
    provider: str = "kaiser"
    model: str = "orchestrator"
    tier: str = "heavy"
    elapsed_seconds: float = 0.0
    tools_used: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    conflicts_resolved: list[str] = field(default_factory=list)
    verification_notes: list[str] = field(default_factory=list)
    cancelled: bool = False
    timestamp: float = field(default_factory=time.time)
    run_id: str = field(default_factory=lambda: f"run_{uuid.uuid4().hex[:8]}")

    def to_legacy_dict(self) -> dict[str, Any]:
        """Compatible dict shape matching original KaiserAgent.run_task() output."""
        return {
            "run_id": self.run_id,
            "reply": self.reply,
            "provider": self.provider,
            "model": self.model,
            "tier": self.tier,
            "elapsed": self.elapsed_seconds,
            "tools_used": self.tools_used,
            "agents_used": [r.agent_name for r in self.results],
            "plan": self.plan.to_dict(),
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cancelled": self.cancelled,
        }
