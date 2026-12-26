"""MasterOrchestrator v3.1 — DAG failure skipping, side-effect-safe retries, review loop, and non-blocking cancel."""

from __future__ import annotations

import concurrent.futures
import time
from typing import Any

from kaiser.agents.base import AgentContext
from kaiser.agents.message_bus import MessageBus
from kaiser.agents.registry import AgentRegistry
from kaiser.agents.specialists import create_default_agents
from kaiser.config import KaiserConfig
from kaiser.core.analyzer import RequestAnalyzer
from kaiser.core.cancellation import CancellationToken
from kaiser.core.events import EventBus
from kaiser.core.planner import TaskPlanner
from kaiser.core.review import ReviewCoordinator, ReviewFeedback
from kaiser.core.router import AgentRouter
from kaiser.core.synthesizer import ResponseSynthesizer
from kaiser.core.types import (
    AgentResult,
    ExecutionReport,
    OrchestrationPlan,
    SubTask,
    TaskComplexity,
    TaskStatus,
)
from kaiser.core.verifier import OutputValidator
from kaiser.llm.router import ModelRouter
from kaiser.llm.types import StreamCallback
from kaiser.memory.manager import MemoryManager
from kaiser.termux import recommended_worker_count, wake_lock
from kaiser.tools import ToolRegistry, create_default_registry
from kaiser.tools.registry import ConfirmCallback


class MasterOrchestrator:
    """Coordinates analysis, planning, parallel DAG execution, review, verification, and synthesis."""

    def __init__(
        self,
        config: KaiserConfig,
        llm: ModelRouter | None = None,
        memory: MemoryManager | None = None,
        tools: ToolRegistry | None = None,
        agents: AgentRegistry | None = None,
        events: EventBus | None = None,
        confirm_callback: ConfirmCallback | None = None,
        enable_review: bool = True,
    ) -> None:
        self.config = config
        self.events = events or EventBus()
        self.llm = llm or ModelRouter(config, events=self.events)
        self.memory = memory or MemoryManager(
            memory_path=config.memory_file,
            db_path=config.db_file,
            session_path=config.session_file,
            max_session_messages=config.max_session_messages,
            events=self.events,
        )
        self.tools = tools or create_default_registry(
            config, self.memory, events=self.events, confirm_callback=confirm_callback
        )
        self.agents = agents or create_default_agents()
        self.bus = MessageBus()

        self.analyzer = RequestAnalyzer()
        self.planner = TaskPlanner(self.agents)
        self.router = AgentRouter(self.agents)
        self.reviewer = ReviewCoordinator(max_revision_rounds=1)
        self.enable_review = enable_review
        self.validator = OutputValidator(config)
        self.synthesizer = ResponseSynthesizer()

        self.conversation: list[dict[str, str]] = self.memory.load_session()
        self.last_plan: OrchestrationPlan | None = None
        self.last_report: ExecutionReport | None = None
        self.last_review: ReviewFeedback | None = None

    def clear_history(self) -> None:
        self.conversation.clear()
        self.bus.clear()
        self.memory.clear_session()

    def _run_subtask_with_retry(
        self,
        task: SubTask,
        dep_outputs: dict[str, str],
        cancel_token: CancellationToken,
        on_stream: StreamCallback | None,
        max_steps_override: int | None,
    ) -> AgentResult:
        agent = self.router.resolve(task)
        attempts = max(1, task.max_retries + 1)
        last_result: AgentResult | None = None

        for attempt in range(attempts):
            if cancel_token.is_cancelled:
                return AgentResult(
                    agent_name=agent.name,
                    task_id=task.id,
                    status=TaskStatus.CANCELLED,
                    output="",
                    error=cancel_token.reason,
                )
            ctx = AgentContext(
                config=self.config,
                llm=self.llm,
                tools=self.tools,
                memory=self.memory,
                bus=self.bus,
                events=self.events,
                conversation=list(self.conversation),
                dependency_outputs=dep_outputs,
                cancel_token=cancel_token,
                on_stream=on_stream,
                max_steps_override=max_steps_override,
            )
            task.status = TaskStatus.RUNNING
            result = agent.run(task, ctx)
            last_result = result
            if result.ok or result.status == TaskStatus.CANCELLED:
                task.status = result.status
                return result

            # CRITICAL SAFETY: Never auto-retry if non-idempotent side effects already executed!
            executed_effects = result.metadata.get("side_effects") or []
            if executed_effects:
                self.events.log(
                    "NO-RETRY",
                    f"Skipping retry for `{agent.name}` to prevent duplicate side effects: {executed_effects}",
                    level="warn",
                )
                result.warnings.append(
                    f"Auto-retry skipped because side-effect tool(s) already ran: {', '.join(executed_effects)}"
                )
                task.status = TaskStatus.FAILED
                return result

            if attempt < attempts - 1:
                self.events.log("RETRY", f"Retrying `{agent.name}` ({attempt + 2}/{attempts})", level="warn")
                time.sleep(0.2)

        task.status = TaskStatus.FAILED
        return last_result or AgentResult(
            agent_name=agent.name,
            task_id=task.id,
            status=TaskStatus.FAILED,
            output="",
            error="Subtask failed after retries.",
        )

    def _execute_dag(
        self,
        plan: OrchestrationPlan,
        cancel_token: CancellationToken,
        on_stream: StreamCallback | None = None,
        max_steps_override: int | None = None,
    ) -> list[AgentResult]:
        remaining: dict[str, SubTask] = {t.id: t for t in plan.subtasks}
        completed_outputs: dict[str, str] = {}
        results_by_id: dict[str, AgentResult] = {}
        max_workers = recommended_worker_count(self.config.max_concurrent_agents)

        while remaining:
            if cancel_token.is_cancelled:
                for tid, task in list(remaining.items()):
                    task.status = TaskStatus.CANCELLED
                    results_by_id[tid] = AgentResult(
                        agent_name=task.agent_name,
                        task_id=tid,
                        status=TaskStatus.CANCELLED,
                        output="",
                        error=cancel_token.reason,
                    )
                break

            # Skip tasks whose hard prerequisite failed/cancelled/skipped!
            skipped_any = False
            for tid, task in list(remaining.items()):
                bad_deps = [
                    d for d in task.depends_on
                    if d in results_by_id and not results_by_id[d].ok
                ]
                if bad_deps and not task.metadata.get("allow_partial_deps"):
                    del remaining[tid]
                    task.status = TaskStatus.SKIPPED
                    reason = f"Skipped because prerequisite(s) failed: {', '.join(bad_deps)}"
                    self.events.log("SKIP", f"[{tid}] {reason}", level="warn")
                    results_by_id[tid] = AgentResult(
                        agent_name=task.agent_name,
                        task_id=tid,
                        status=TaskStatus.SKIPPED,
                        output="",
                        error=reason,
                    )
                    skipped_any = True
            if skipped_any and not remaining:
                break

            ready = [
                t for t in remaining.values()
                if all(dep in results_by_id for dep in t.depends_on)
            ]
            if not ready:
                if skipped_any:
                    continue
                # Cycle safety fallback: break deadlock gracefully.
                ready = [next(iter(remaining.values()))]

            if len(ready) == 1:
                task = ready[0]
                del remaining[task.id]
                dep_out = {d: completed_outputs[d] for d in task.depends_on if d in completed_outputs}
                stream_cb = on_stream if (len(plan.subtasks) == 1 and not task.depends_on) else None
                res = self._run_subtask_with_retry(task, dep_out, cancel_token, stream_cb, max_steps_override)
                results_by_id[task.id] = res
                if res.ok:
                    completed_outputs[task.id] = res.output
                continue

            workers = min(max_workers, len(ready))
            self.events.log("PARALLEL", f"Executing {len(ready)} subtasks concurrently (workers={workers})")
            pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
            future_map = {}
            try:
                for task in ready:
                    del remaining[task.id]
                    dep_out = {d: completed_outputs[d] for d in task.depends_on if d in completed_outputs}
                    fut = pool.submit(
                        self._run_subtask_with_retry,
                        task,
                        dep_out,
                        cancel_token,
                        None,
                        max_steps_override,
                    )
                    future_map[fut] = task

                for fut in concurrent.futures.as_completed(future_map):
                    task = future_map[fut]
                    if cancel_token.is_cancelled:
                        task.status = TaskStatus.CANCELLED
                        results_by_id[task.id] = AgentResult(
                            agent_name=task.agent_name,
                            task_id=task.id,
                            status=TaskStatus.CANCELLED,
                            output="",
                            error=cancel_token.reason,
                        )
                        continue
                    try:
                        res = fut.result(timeout=task.timeout_seconds)
                    except concurrent.futures.TimeoutError:
                        task.status = TaskStatus.FAILED
                        res = AgentResult(
                            agent_name=task.agent_name,
                            task_id=task.id,
                            status=TaskStatus.FAILED,
                            output="",
                            error=f"Timed out after {task.timeout_seconds}s",
                        )
                    except Exception as err:
                        task.status = TaskStatus.FAILED
                        res = AgentResult(
                            agent_name=task.agent_name,
                            task_id=task.id,
                            status=TaskStatus.FAILED,
                            output="",
                            error=self.config.mask_secrets(str(err)),
                        )
                    results_by_id[task.id] = res
                    if res.ok:
                        completed_outputs[task.id] = res.output
            finally:
                # Non-blocking shutdown when cancelled prevents UI freezes on Termux.
                pool.shutdown(wait=not cancel_token.is_cancelled, cancel_futures=True)

        return [results_by_id[t.id] for t in plan.subtasks if t.id in results_by_id]

    def _run_review_and_revision(
        self,
        goal: str,
        results: list[AgentResult],
        cancel_token: CancellationToken,
    ) -> tuple[list[AgentResult], ReviewFeedback]:
        """Structured Reviewer -> optional 1-round targeted Revision pass for complex tasks."""
        feedback = self.reviewer.quick_audit(goal, results)
        self.events.log(
            "REVIEW",
            f"score={feedback.score:.2f} approved={feedback.approved} issues={len(feedback.issues)}",
            level="success" if feedback.approved else "warn",
        )
        if feedback.approved or not feedback.target_agent or not feedback.revision_instructions or cancel_token.is_cancelled:
            return results, feedback

        target_res = next(
            (r for r in results if r.agent_name == feedback.target_agent and r.status == TaskStatus.SUCCEEDED),
            None,
        )
        if target_res is None:
            return results, feedback
        # Never auto-revise tasks that already caused irreversible side effects.
        if target_res.metadata.get("side_effects"):
            return results, feedback

        agent = self.agents.get(feedback.target_agent)
        if agent is None:
            return results, feedback

        self.events.log("REVISE", f"Requesting 1-round fix from `{agent.name}`", level="info")
        rev_task = SubTask(
            id=f"{target_res.task_id}_rev",
            title=f"Revise {agent.name} output",
            instruction=(
                f"Original Goal: {goal}\n\n"
                f"Previous Output:\n{target_res.output[:2000]}\n\n"
                f"Reviewer Feedback:\n{feedback.revision_instructions}\n\n"
                "Provide the corrected final answer."
            ),
            agent_name=agent.name,
            tier=target_res.tier,
            max_retries=0,
            timeout_seconds=self.config.agent_timeout_seconds,
        )
        rev_res = self._run_subtask_with_retry(rev_task, {}, cancel_token, None, max_steps_override=2)
        if rev_res.ok:
            updated = [rev_res if r is target_res else r for r in results]
            post_feedback = self.reviewer.quick_audit(goal, updated)
            return updated, post_feedback
        return results, feedback

    def run(
        self,
        user_input: str,
        forced_tier: str = "auto",
        marathon_mode: bool = False,
        on_stream: StreamCallback | None = None,
        cancel_token: CancellationToken | None = None,
        custom_plan: OrchestrationPlan | None = None,
        use_review: bool | None = None,
    ) -> ExecutionReport:
        t0 = time.monotonic()
        token = cancel_token or CancellationToken(
            timeout_seconds=self.config.agent_timeout_seconds * (3 if marathon_mode else 2)
        )
        self.bus.clear()

        analysis = self.analyzer.analyze(user_input, forced_tier=forced_tier)
        plan = custom_plan or self.planner.plan(analysis, timeout_seconds=self.config.agent_timeout_seconds)
        self.last_plan = plan

        self.events.emit(
            "plan",
            "PLAN",
            f"{plan.complexity.value.upper()} · {len(plan.subtasks)} task(s) · {plan.rationale}",
            level="info",
            meta=plan.to_dict(),
        )

        max_steps = (
            self.config.marathon_max_steps
            if marathon_mode
            else (self.config.normal_max_steps if plan.complexity == TaskComplexity.MODERATE else None)
        )
        use_wake = marathon_mode or analysis.tier == "heavy"

        with wake_lock(enabled=use_wake):
            results = self._execute_dag(plan, token, on_stream=on_stream, max_steps_override=max_steps)

        should_review = (
            use_review
            if use_review is not None
            else (self.enable_review and plan.complexity == TaskComplexity.COMPLEX)
        )
        review_feedback: ReviewFeedback | None = None
        if should_review and not token.is_cancelled:
            results, review_feedback = self._run_review_and_revision(user_input, results, token)
        self.last_review = review_feedback

        verification_notes, conflicts = self.validator.validate(results)
        if review_feedback and review_feedback.issues:
            for iss in review_feedback.issues[:4]:
                if iss not in verification_notes:
                    verification_notes.append(f"[review] {iss}")

        final_reply = self.synthesizer.synthesize(
            goal=user_input,
            results=results,
            verification_notes=verification_notes,
            conflicts=conflicts,
            llm=self.llm,
            use_llm_merge=len([r for r in results if r.ok]) > 1 and not token.is_cancelled,
        )

        all_tools = [t for r in results for t in r.tools_used]
        total_in = sum(r.input_tokens for r in results)
        total_out = sum(r.output_tokens for r in results)
        last_ok = next((r for r in reversed(results) if r.ok), results[-1] if results else None)
        provider = last_ok.provider if last_ok else "kaiser"
        model = last_ok.model if last_ok else "orchestrator"
        tier = last_ok.tier if last_ok else analysis.tier
        cancelled = any(r.status == TaskStatus.CANCELLED for r in results)
        elapsed = time.monotonic() - t0

        report = ExecutionReport(
            request=user_input,
            reply=final_reply,
            plan=plan,
            results=results,
            provider=provider,
            model=model,
            tier=tier,
            elapsed_seconds=elapsed,
            tools_used=len(all_tools),
            input_tokens=total_in,
            output_tokens=total_out,
            conflicts_resolved=conflicts,
            verification_notes=verification_notes,
            cancelled=cancelled,
        )
        self.last_report = report

        if not cancelled:
            self.conversation.append({"role": "user", "content": user_input})
            self.conversation.append({"role": "assistant", "content": final_reply})
            self.memory.save_session(self.conversation)
            self.memory.auto_capture_from_turn(user_input, all_tools)

        status = "cancelled" if cancelled else ("succeeded" if any(r.ok for r in results) else "failed")
        self.memory.store.record_execution(
            run_id=report.run_id,
            request=user_input,
            reply_preview=final_reply,
            agents_used=[r.agent_name for r in results],
            tools_count=len(all_tools),
            provider=provider,
            model=model,
            tier=tier,
            input_tokens=total_in,
            output_tokens=total_out,
            elapsed_seconds=elapsed,
            status=status,
        )
        return report

    def run_task(
        self,
        user_input: str,
        forced_tier: str = "auto",
        marathon_mode: bool = False,
    ) -> dict[str, Any]:
        return self.run(user_input, forced_tier=forced_tier, marathon_mode=marathon_mode).to_legacy_dict()

    def preview_plan(self, goal: str, use_llm: bool = False) -> OrchestrationPlan:
        analysis = self.analyzer.analyze(goal)
        if use_llm:
            return self.planner.plan_with_llm(goal, self.llm, timeout_seconds=self.config.agent_timeout_seconds)
        return self.planner.plan(analysis, timeout_seconds=self.config.agent_timeout_seconds)
