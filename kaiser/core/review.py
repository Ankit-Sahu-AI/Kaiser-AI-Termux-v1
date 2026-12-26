"""Structured review & verification agents + deterministic fallback verification."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from kaiser.agents.base import BaseAgent, parse_json_object
from kaiser.core.types import AgentResult, TaskStatus
from kaiser.llm.router import ModelRouter
from kaiser.memory.sanitizer import detect_prompt_injection

_REVIEW_ISSUE_WORDS = re.compile(r"\b(bug|error|missing|incorrect|hallucinat|unsafe|vulnerable|broken|contradict)\b", re.IGNORECASE)


@dataclass
class ReviewFeedback:
    approved: bool
    score: float  # 0.0 - 1.0
    issues: list[str] = field(default_factory=list)
    revision_instructions: str = ""
    target_agent: str = ""
    reviewer_notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "approved": self.approved,
            "score": round(self.score, 2),
            "issues": list(self.issues),
            "target_agent": self.target_agent,
            "revision_instructions": self.revision_instructions,
        }


class ReviewCoordinator:
    """Runs targeted quality review on complex multi-agent outputs before final synthesis.

    Uses lightweight deterministic checks FIRST; invokes an LLM reviewer only when
    complex outputs warrant deeper critique (bounded to 1 revision round).
    """

    def __init__(self, max_revision_rounds: int = 1) -> None:
        self.max_revision_rounds = max(0, max_revision_rounds)

    def quick_audit(self, goal: str, results: list[AgentResult]) -> ReviewFeedback:
        """Zero-token deterministic audit catching errors, prompt injection, and missing work."""
        issues: list[str] = []
        target = ""
        score = 1.0

        succeeded = [r for r in results if r.status == TaskStatus.SUCCEEDED]
        failed = [r for r in results if r.status == TaskStatus.FAILED]

        if not succeeded:
            return ReviewFeedback(
                approved=False,
                score=0.0,
                issues=["No specialist subtask succeeded."],
                reviewer_notes="All subtasks failed or were cancelled.",
            )

        for r in failed:
            issues.append(f"Subtask `{r.agent_name}` failed: {r.error[:120]}")
            score -= 0.25

        for r in succeeded:
            if len(r.output.strip()) < 10:
                issues.append(f"`{r.agent_name}` produced an overly brief/empty answer.")
                target = target or r.agent_name
                score -= 0.2
            for w in r.warnings:
                if "syntax" in w.lower():
                    issues.append(f"`{r.agent_name}` syntax warning: {w}")
                    target = target or r.agent_name
                    score -= 0.25
            inj = detect_prompt_injection(r.output)
            if inj:
                issues.append(f"`{r.agent_name}` output contains suspicious injection markers: {', '.join(inj)}")
                target = target or r.agent_name
                score -= 0.2

        score = max(0.0, min(1.0, score))
        approved = score >= 0.7 and not any("syntax warning" in i for i in issues)
        rev = ""
        if not approved and target:
            rev = "Fix the following review issues without repeating side effects:\n- " + "\n- ".join(issues[:4])
        return ReviewFeedback(
            approved=approved,
            score=score,
            issues=issues,
            revision_instructions=rev,
            target_agent=target,
            reviewer_notes="Deterministic pre-review",
        )

    def llm_review(
        self,
        goal: str,
        results: list[AgentResult],
        llm: ModelRouter,
    ) -> ReviewFeedback:
        """Ask a lightweight reviewer call to catch factual/logical flaws across specialist outputs."""
        det = self.quick_audit(goal, results)
        if not det.approved:
            return det

        snippets = "\n\n".join(
            f"### {r.agent_name}\n{r.output[:1400]}"
            for r in results
            if r.status == TaskStatus.SUCCEEDED
        )
        prompt = (
            "You are Kaiser AI's Reviewer Agent. Critically inspect the specialist outputs against the user goal.\n"
            "Identify concrete mistakes, omissions, security risks, or contradictions.\n"
            'Reply ONLY with JSON: {"approved": true|false, "score": 0.0-1.0, "issues": ["..."], "target_agent": "<name or empty>", "revision_instructions": "..."}\n\n'
            f"User Goal: {goal}\n\n{snippets}"
        )
        try:
            resp = llm.chat(
                messages=[{"role": "user", "content": prompt}],
                tier="light",
                use_cache=False,
                temperature=0.1,
                agent_name="reviewer",
            )
            parsed = parse_json_object(resp.content)
            if not isinstance(parsed, dict) or "approved" not in parsed:
                return det
            approved = bool(parsed.get("approved", True))
            score = float(parsed.get("score", det.score))
            issues = [str(i) for i in (parsed.get("issues") or [])][:5]
            return ReviewFeedback(
                approved=approved,
                score=max(0.0, min(1.0, score)),
                issues=issues,
                target_agent=str(parsed.get("target_agent") or ""),
                revision_instructions=str(parsed.get("revision_instructions") or ""),
                reviewer_notes="LLM reviewer pass",
            )
        except Exception:
            return det
