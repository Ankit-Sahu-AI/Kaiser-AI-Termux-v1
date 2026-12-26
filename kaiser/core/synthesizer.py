"""ResponseSynthesizer — merges one or multiple specialist results into one coherent reply."""

from __future__ import annotations

from kaiser.core.types import AgentResult, TaskStatus
from kaiser.llm.router import ModelRouter


class ResponseSynthesizer:
    """Combines specialist agent outputs cleanly without redundant LLM calls."""

    def synthesize(
        self,
        goal: str,
        results: list[AgentResult],
        verification_notes: list[str],
        conflicts: list[str],
        llm: ModelRouter | None = None,
        use_llm_merge: bool = False,
    ) -> str:
        succeeded = [r for r in results if r.status == TaskStatus.SUCCEEDED and r.output.strip()]
        failed = [r for r in results if r.status == TaskStatus.FAILED]
        cancelled = [r for r in results if r.status == TaskStatus.CANCELLED]

        if not succeeded:
            if cancelled:
                return f"Task was cancelled before completion ({cancelled[0].error or 'interrupted'})."
            if failed:
                err_lines = "\n".join(f"- **{r.agent_name}**: {r.error}" for r in failed)
                return f"Unable to complete task — specialist agent(s) failed:\n{err_lines}"
            return "No output was produced."

        # Fast path: single specialist succeeded (zero synthesis overhead!).
        if len(succeeded) == 1 and not failed and not conflicts:
            reply = succeeded[0].output.strip()
            if verification_notes:
                warn_block = "\n".join(f"- {n}" for n in verification_notes[:5])
                reply += f"\n\n**Verification Notes:**\n{warn_block}"
            return reply

        # Optional LLM merge when multiple agents contributed substantial outputs.
        if use_llm_merge and llm is not None and len(succeeded) > 1:
            try:
                sections = "\n\n".join(
                    f"### Specialist: {r.agent_name} (confidence={r.confidence:.2f})\n{r.output[:2500]}"
                    for r in succeeded
                )
                conflict_note = ("\nConflicts resolved:\n" + "\n".join(conflicts)) if conflicts else ""
                prompt = (
                    f"Synthesize these specialist outputs into one clear, unified final answer for the user.\n"
                    f"User Goal: {goal}\n"
                    f"{conflict_note}\n\n"
                    f"{sections}\n\n"
                    "Eliminate duplication, keep verified numbers/paths/URLs intact, and clearly note any unresolved warnings."
                )
                resp = llm.chat(
                    messages=[{"role": "user", "content": prompt}],
                    tier="light",
                    use_cache=False,
                    temperature=0.15,
                    agent_name="synthesizer",
                )
                if resp.content.strip():
                    return resp.content.strip()
            except Exception:
                pass

        # Deterministic clean merge (always succeeds, zero extra API quota).
        blocks: list[str] = []
        for r in succeeded:
            title = r.agent_name.replace("_", " ").title()
            blocks.append(f"### {title}\n{r.output.strip()}")

        if conflicts:
            blocks.append("### Conflict Resolution\n" + "\n".join(f"- {c}" for c in conflicts))
        if failed:
            blocks.append("### Incomplete Subtasks\n" + "\n".join(f"- **{r.agent_name}**: {r.error}" for r in failed))
        if verification_notes:
            blocks.append("### Verification Notes\n" + "\n".join(f"- {n}" for n in verification_notes[:6]))

        return "\n\n".join(blocks).strip()
