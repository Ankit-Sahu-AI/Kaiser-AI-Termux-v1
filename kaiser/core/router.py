"""AgentRouter — resolves subtasks to registered specialist agents with graceful fallback."""

from __future__ import annotations

from kaiser.agents.base import BaseAgent
from kaiser.agents.registry import AgentRegistry
from kaiser.core.types import SubTask


class AgentRouter:
    """Selects the best registered specialist agent for a given SubTask."""

    def __init__(self, registry: AgentRegistry, fallback_agent: str = "reasoning") -> None:
        self.registry = registry
        self.fallback_agent = fallback_agent

    def resolve(self, task: SubTask) -> BaseAgent:
        agent = self.registry.get(task.agent_name)
        if agent is not None:
            return agent
        fallback = self.registry.get(self.fallback_agent)
        if fallback is not None:
            return fallback
        all_agents = self.registry.all()
        if not all_agents:
            raise RuntimeError("No specialist agents registered.")
        return all_agents[0]
