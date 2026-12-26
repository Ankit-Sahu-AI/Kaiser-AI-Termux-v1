"""OutputValidator and ConflictResolver for reflection, safety checks, and consistency."""

from __future__ import annotations

import re

from kaiser.config import KaiserConfig
from kaiser.core.types import AgentResult, TaskStatus

_SECURITY_BLOCK_RE = re.compile(r"\b(high\s+severity|critical\s+vulnerability|hardcoded_)\b", re.IGNORECASE)
_SUCCESS_CLAIM_RE = re.compile(r"\b(all\s+clear|no\s+issues\s+found|completely\s+safe|100%\s+secure)\b", re.IGNORECASE)


class OutputValidator:
    """Validates specialist agent outputs and resolves contradictions across results."""

    def __init__(self, config: KaiserConfig) -> None:
        self.config = config

    def validate(self, results: list[AgentResult]) -> tuple[list[str], list[str]]:
        """Return (verification_notes, conflicts_resolved)."""
        notes: list[str] = []
        conflicts: list[str] = []

        succeeded = [r for r in results if r.status == TaskStatus.SUCCEEDED]
        failed = [r for r in results if r.status == TaskStatus.FAILED]

        if failed:
            for r in failed:
                notes.append(f"Agent `{r.agent_name}` failed: {r.error[:120]}")

        for r in succeeded:
            masked = self.config.mask_secrets(r.output)
            if masked != r.output:
                r.output = masked
                notes.append(f"Redacted potential secret in `{r.agent_name}` output.")
            for w in r.warnings:
                notes.append(f"[{r.agent_name}] {w}")

        # Conflict check: security agent flags HIGH issue while another agent claims "completely safe".
        sec_results = [r for r in succeeded if r.agent_name == "security"]
        other_results = [r for r in succeeded if r.agent_name != "security"]
        if sec_results and any(_SECURITY_BLOCK_RE.search(r.output) for r in sec_results):
            for other in other_results:
                if _SUCCESS_CLAIM_RE.search(other.output):
                    conflict = (
                        f"Resolved conflict: `{other.agent_name}` claimed safe/clean, "
                        "but `security` agent flagged high-severity findings. Prioritized `security`."
                    )
                    conflicts.append(conflict)
                    other.confidence = min(other.confidence, 0.5)

        # Conflict check: failed tool warnings inside an otherwise succeeded task.
        for r in succeeded:
            if "ERROR:" in r.output and "explained" not in r.output.lower():
                r.confidence = min(r.confidence, 0.7)

        return notes, conflicts
