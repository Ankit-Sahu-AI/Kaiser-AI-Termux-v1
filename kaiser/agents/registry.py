"""Registry for specialist agents supporting dynamic lookup and capability matrix export."""

from __future__ import annotations

from kaiser.agents.base import BaseAgent


class AgentRegistry:
    def __init__(self) -> None:
        self._agents: dict[str, BaseAgent] = {}

    def register(self, agent: BaseAgent) -> None:
        self._agents[agent.name.lower()] = agent

    def get(self, name: str) -> BaseAgent | None:
        return self._agents.get(name.lower())

    def has(self, name: str) -> bool:
        return name.lower() in self._agents

    def names(self) -> list[str]:
        return sorted(self._agents.keys())

    def all(self) -> list[BaseAgent]:
        return [self._agents[k] for k in sorted(self._agents)]

    def capability_matrix(self) -> list[dict[str, object]]:
        rows: list[dict[str, object]] = []
        for agent in self.all():
            s = agent.spec
            rows.append(
                {
                    "name": s.name,
                    "role": s.role,
                    "tier": s.default_tier,
                    "max_steps": s.max_steps,
                    "tools": list(s.allowed_tools),
                    "description": s.description,
                }
            )
        return rows
