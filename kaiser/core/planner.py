"""TaskPlanner — creates fast single-step plans or multi-agent DAG plans with dependencies."""

from __future__ import annotations

from kaiser.agents.base import parse_json_object
from kaiser.agents.registry import AgentRegistry
from kaiser.core.types import OrchestrationPlan, RequestAnalysis, SubTask, TaskComplexity
from kaiser.llm.router import ModelRouter

# Execution ordering rules for multi-agent collaboration DAGs:
# Phase 0 (independent gatherers can run concurrently): research, web_intel, data_analysis, mathematics, file_manager
# Phase 1 (builders/implementers depend on phase 0): coding, python
# Phase 2 (verifiers/deployers depend on phase 1): security, automation
_PHASE_MAP: dict[str, int] = {
    "research": 0,
    "web_intel": 0,
    "data_analysis": 0,
    "mathematics": 0,
    "file_manager": 0,
    "reasoning": 0,
    "coding": 1,
    "python": 1,
    "security": 2,
    "automation": 2,
}

_ROLE_OBJECTIVES: dict[str, str] = {
    "research": "Gather verified facts, references, and context relevant to the request.",
    "web_intel": "Inspect referenced URLs/APIs safely and extract structured facts.",
    "data_analysis": "Profile and analyze relevant CSV/JSON datasets with exact metrics.",
    "mathematics": "Compute and verify all quantitative expressions and formulas.",
    "file_manager": "Inspect/locate relevant files and workspace structure.",
    "coding": "Design, write, or modify the requested code/files cleanly.",
    "python": "Write, run, and verify Python code solving the task.",
    "security": "Audit the relevant code, commands, or outputs for security issues and secrets.",
    "automation": "Execute validated shell/server/Termux operations and report live status.",
    "reasoning": "Provide clear logical analysis and recommendations.",
}


class TaskPlanner:
    """Decomposes complex tasks into executable DAGs without slowing down simple requests."""

    def __init__(self, agents: AgentRegistry, max_subtasks: int = 5) -> None:
        self.agents = agents
        self.max_subtasks = max(1, max_subtasks)

    def plan(self, analysis: RequestAnalysis, timeout_seconds: int = 90) -> OrchestrationPlan:
        if analysis.complexity != TaskComplexity.COMPLEX or len(analysis.candidate_agents) <= 1:
            agent_name = analysis.primary_agent if self.agents.has(analysis.primary_agent) else "reasoning"
            single = SubTask(
                id="t_1",
                title=f"Handle with {agent_name}",
                instruction=analysis.raw_input,
                agent_name=agent_name,
                depends_on=[],
                tier=analysis.tier,
                timeout_seconds=timeout_seconds,
                requires_verification=(agent_name in ("coding", "security", "automation")),
            )
            return OrchestrationPlan(
                goal=analysis.raw_input,
                complexity=analysis.complexity,
                subtasks=[single],
                rationale=f"Direct routing to `{agent_name}` ({analysis.complexity.value} task).",
            )

        selected = [a for a in analysis.candidate_agents if self.agents.has(a)][: self.max_subtasks]
        if not selected:
            selected = ["reasoning"]

        subtasks: list[SubTask] = []
        phase_ids: dict[int, list[str]] = {}

        # Sort by execution phase so dependencies flow cleanly forward.
        ordered = sorted(selected, key=lambda a: (_PHASE_MAP.get(a, 1), selected.index(a)))
        for idx, agent_name in enumerate(ordered, start=1):
            phase = _PHASE_MAP.get(agent_name, 1)
            deps: list[str] = []
            # Depend on immediately preceding populated phase(s).
            prev_phases = [p for p in sorted(phase_ids.keys()) if p < phase]
            if prev_phases:
                deps = list(phase_ids[prev_phases[-1]])

            tid = f"t_{idx}_{agent_name}"
            objective = _ROLE_OBJECTIVES.get(agent_name, f"Execute {agent_name} portion of the request.")
            instruction = (
                f"Overall User Goal: {analysis.raw_input}\n\n"
                f"Your Specialist Role ({agent_name}): {objective}\n"
                "Focus strictly on your domain contribution and keep output concise for synthesis."
            )
            subtasks.append(
                SubTask(
                    id=tid,
                    title=f"{agent_name.replace('_', ' ').title()} subtask",
                    instruction=instruction,
                    agent_name=agent_name,
                    depends_on=deps,
                    tier=analysis.tier,
                    timeout_seconds=timeout_seconds,
                    requires_verification=(agent_name in ("coding", "security", "automation")),
                )
            )
            phase_ids.setdefault(phase, []).append(tid)

        return OrchestrationPlan(
            goal=analysis.raw_input,
            complexity=TaskComplexity.COMPLEX,
            subtasks=subtasks,
            rationale=f"Multi-agent DAG across: {', '.join(ordered)} (concurrent within phases).",
        )

    def plan_with_llm(self, goal: str, llm: ModelRouter, timeout_seconds: int = 90) -> OrchestrationPlan:
        """Optional LLM-assisted decomposition used for explicit `/plan` requests."""
        agent_desc = "\n".join(
            f"- {a.name}: {a.spec.description}" for a in self.agents.all()
        )
        prompt = (
            "Decompose the user goal into 2-4 minimal subtasks assigned to the best specialist agents.\n"
            f"Available agents:\n{agent_desc}\n\n"
            'Reply ONLY with JSON: {"rationale": "...", "subtasks": [{"id": "s1", "title": "...", "agent": "<name>", "instruction": "...", "depends_on": []}]}\n\n'
            f"Goal: {goal}"
        )
        resp = llm.chat(
            messages=[{"role": "user", "content": prompt}],
            tier="light",
            use_cache=False,
            temperature=0.1,
            agent_name="planner",
        )
        parsed = parse_json_object(resp.content)
        raw_tasks = (parsed or {}).get("subtasks")
        if not isinstance(raw_tasks, list) or not raw_tasks:
            raise ValueError("Planner did not return valid subtasks JSON.")

        valid_ids: set[str] = set()
        subtasks: list[SubTask] = []
        for idx, item in enumerate(raw_tasks[: self.max_subtasks], start=1):
            if not isinstance(item, dict):
                continue
            tid = str(item.get("id") or f"s{idx}")
            agent_name = str(item.get("agent") or "reasoning").lower()
            if not self.agents.has(agent_name):
                agent_name = "reasoning"
            deps = [str(d) for d in (item.get("depends_on") or []) if str(d) in valid_ids]
            subtasks.append(
                SubTask(
                    id=tid,
                    title=str(item.get("title") or f"{agent_name} task"),
                    instruction=str(item.get("instruction") or goal),
                    agent_name=agent_name,
                    depends_on=deps,
                    tier="heavy",
                    timeout_seconds=timeout_seconds,
                )
            )
            valid_ids.add(tid)

        if not subtasks:
            raise ValueError("No usable subtasks parsed from planner output.")

        complexity = TaskComplexity.COMPLEX if len(subtasks) > 1 else TaskComplexity.MODERATE
        return OrchestrationPlan(
            goal=goal,
            complexity=complexity,
            subtasks=subtasks,
            rationale=str((parsed or {}).get("rationale") or "LLM-assisted task decomposition"),
        )
