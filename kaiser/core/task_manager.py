"""Persistent resumable TaskManager backed by SQLite with duplicate side-effect prevention."""

from __future__ import annotations

import json
import threading
import uuid
from typing import Any

from kaiser.core.cancellation import CancellationToken
from kaiser.core.orchestrator import MasterOrchestrator
from kaiser.core.types import OrchestrationPlan, SubTask, TaskStatus


class TaskManager:
    """Creates, decomposes, persists, executes, cancels, and safely resumes multi-step tasks."""

    def __init__(self, orchestrator: MasterOrchestrator) -> None:
        self.orch = orchestrator
        self.store = orchestrator.memory.store
        self._active_tokens: dict[str, CancellationToken] = {}
        self._bg_threads: dict[str, threading.Thread] = {}
        self._lock = threading.Lock()

    def create_task(self, goal: str, title: str = "", custom_plan: OrchestrationPlan | None = None) -> dict[str, Any]:
        task_id = f"job_{uuid.uuid4().hex[:8]}"
        plan = custom_plan or self.orch.preview_plan(goal, use_llm=False)
        task_title = (title or goal).strip()[:80]
        self.store.upsert_managed_task(
            task_id=task_id,
            title=task_title,
            goal=goal,
            status=TaskStatus.PENDING.value,
            progress=0.0,
            plan_json=json.dumps(plan.to_dict()),
        )
        for sub in plan.subtasks:
            self.store.upsert_managed_subtask(
                task_id=task_id,
                subtask_id=sub.id,
                title=sub.title,
                agent_name=sub.agent_name,
                instruction=sub.instruction,
                depends_on=sub.depends_on,
                status=TaskStatus.PENDING.value,
            )
        return self.store.get_managed_task(task_id) or {"task_id": task_id}

    def list_tasks(self, limit: int = 20) -> list[dict[str, Any]]:
        return self.store.list_managed_tasks(limit=limit)

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        return self.store.get_managed_task(task_id)

    def cancel_task(self, task_id: str) -> bool:
        with self._lock:
            tok = self._active_tokens.get(task_id)
        if tok is not None:
            tok.cancel("Cancelled via TaskManager")
        data = self.store.get_managed_task(task_id)
        if not data:
            return False
        self.store.upsert_managed_task(
            task_id=task_id,
            title=data["title"],
            goal=data["goal"],
            status=TaskStatus.CANCELLED.value,
            progress=float(data["progress"]),
            plan_json=data["plan_json"],
            last_error="Cancelled by user",
        )
        return True

    def run_task(self, task_id: str, resume: bool = True) -> dict[str, Any]:
        """Execute (or resume) a persistent task — skips already-succeeded subtasks!"""
        data = self.store.get_managed_task(task_id)
        if not data:
            raise ValueError(f"Task '{task_id}' not found.")

        token = CancellationToken(timeout_seconds=self.orch.config.agent_timeout_seconds * 4)
        with self._lock:
            self._active_tokens[task_id] = token

        try:
            self.store.upsert_managed_task(
                task_id=task_id,
                title=data["title"],
                goal=data["goal"],
                status=TaskStatus.RUNNING.value,
                progress=float(data["progress"]),
                plan_json=data["plan_json"],
            )

            sub_rows = data.get("subtasks") or []
            total = max(1, len(sub_rows))
            completed_outputs: dict[str, str] = {}
            failed_ids: set[str] = set()
            done_count = 0

            # Seed outputs from previously succeeded subtasks so resume never repeats work!
            for row in sub_rows:
                if resume and row["status"] == TaskStatus.SUCCEEDED.value:
                    completed_outputs[row["subtask_id"]] = row["output"]
                    done_count += 1

            for row in sub_rows:
                sid = row["subtask_id"]
                if resume and row["status"] == TaskStatus.SUCCEEDED.value:
                    continue
                if token.is_cancelled:
                    self.store.upsert_managed_subtask(
                        task_id, sid, row["title"], row["agent_name"],
                        row["instruction"], row["depends_on"], TaskStatus.CANCELLED.value,
                        error=token.reason,
                    )
                    break

                # Prevent running if prerequisite failed.
                bad_deps = [d for d in row["depends_on"] if d in failed_ids]
                if bad_deps:
                    failed_ids.add(sid)
                    self.store.upsert_managed_subtask(
                        task_id, sid, row["title"], row["agent_name"],
                        row["instruction"], row["depends_on"], TaskStatus.SKIPPED.value,
                        error=f"Prerequisite failed: {', '.join(bad_deps)}",
                    )
                    continue

                # Prevent blindly re-running an interrupted subtask that already performed side effects!
                prior_fx = row.get("side_effects") or []
                if resume and row["status"] in (TaskStatus.FAILED.value, TaskStatus.RUNNING.value) and prior_fx:
                    failed_ids.add(sid)
                    self.store.upsert_managed_subtask(
                        task_id, sid, row["title"], row["agent_name"],
                        row["instruction"], row["depends_on"], TaskStatus.FAILED.value,
                        side_effects=prior_fx,
                        error=f"Blocked auto-resume: prior side effects already executed ({', '.join(prior_fx)})",
                    )
                    continue

                self.store.upsert_managed_subtask(
                    task_id, sid, row["title"], row["agent_name"],
                    row["instruction"], row["depends_on"], TaskStatus.RUNNING.value,
                )

                sub = SubTask(
                    id=sid,
                    title=row["title"],
                    instruction=row["instruction"],
                    agent_name=row["agent_name"],
                    depends_on=row["depends_on"],
                    max_retries=0,
                    timeout_seconds=self.orch.config.agent_timeout_seconds,
                )
                dep_out = {d: completed_outputs[d] for d in sub.depends_on if d in completed_outputs}
                res = self.orch._run_subtask_with_retry(sub, dep_out, token, None, None)

                fx = list(res.metadata.get("side_effects") or [])
                self.store.upsert_managed_subtask(
                    task_id, sid, row["title"], row["agent_name"],
                    row["instruction"], row["depends_on"], res.status.value,
                    output=res.output,
                    side_effects=fx,
                    error=res.error,
                )
                if res.ok:
                    completed_outputs[sid] = res.output
                    done_count += 1
                else:
                    failed_ids.add(sid)

                self.store.upsert_managed_task(
                    task_id=task_id,
                    title=data["title"],
                    goal=data["goal"],
                    status=TaskStatus.RUNNING.value,
                    progress=done_count / float(total),
                    plan_json=data["plan_json"],
                )

            final_status = (
                TaskStatus.CANCELLED.value
                if token.is_cancelled
                else (TaskStatus.SUCCEEDED.value if not failed_ids and done_count == total else TaskStatus.FAILED.value)
            )
            last_err = token.reason if token.is_cancelled else (f"{len(failed_ids)} subtask(s) failed" if failed_ids else "")
            self.store.upsert_managed_task(
                task_id=task_id,
                title=data["title"],
                goal=data["goal"],
                status=final_status,
                progress=done_count / float(total),
                plan_json=data["plan_json"],
                last_error=last_err,
            )
            return self.store.get_managed_task(task_id) or {}
        finally:
            with self._lock:
                self._active_tokens.pop(task_id, None)

    def start_background(self, task_id: str, resume: bool = True) -> bool:
        """Optional opt-in background execution (never runs automatically)."""
        with self._lock:
            existing = self._bg_threads.get(task_id)
            if existing and existing.is_alive():
                return False
            t = threading.Thread(target=self.run_task, args=(task_id, resume), daemon=True, name=f"kaiser-{task_id}")
            self._bg_threads[task_id] = t
            t.start()
            return True
