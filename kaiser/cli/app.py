"""Interactive CLI REPL for Kaiser AI v3.0 — Autonomous Multi-Agent Intelligence System."""

from __future__ import annotations

import argparse
import getpass
import logging
import sys
from pathlib import Path

from kaiser import __version__
from kaiser.cli.diagnostics import run_diagnostics
from kaiser.config import KaiserConfig
from kaiser.core.events import EventBus
from kaiser.core.orchestrator import MasterOrchestrator
from kaiser.logging_setup import setup_logging
from kaiser.tools import list_active_servers_text, stop_servers_action
from kaiser.ui.terminal import TerminalUI


def _default_confirm(prompt_text: str) -> bool:
    if not sys.stdin.isatty():
        return False
    try:
        return input(prompt_text).strip().lower() == "y"
    except (EOFError, KeyboardInterrupt):
        return False


def _interactive_key_setup(orchestrator: MasterOrchestrator, ui: TerminalUI, force: bool = False) -> None:
    cfg = orchestrator.config
    if cfg.get_configured_provider_names() and not force:
        return
    print(f"\n{ui.BOLD}{ui.YELLOW}🔐 Kaiser AI API Key Setup (hidden input -> .env chmod 600){ui.RESET}")
    print(f"{ui.DIM}{ui.GRAY}Press Enter to skip/keep existing keys. Input is hidden for safety.{ui.RESET}\n")

    updates: dict[str, str] = {}
    for prov in cfg.providers:
        if not prov.requires_key:
            continue
        existing = cfg.get_valid_api_key(prov.env_key)
        status = "already set — Enter to keep" if existing else "optional — Enter to skip"
        try:
            entered = getpass.getpass(f"  {prov.env_key} ({status}): ").strip()
        except (KeyboardInterrupt, EOFError):
            print()
            break
        if entered:
            updates[prov.env_key] = entered

    if updates:
        cfg.update_env_values(updates)
        orchestrator.llm.reset_state()
        active = cfg.get_configured_provider_names()
        print(f"{ui.GREEN}✅ Saved! Active providers: {', '.join(active)}{ui.RESET}")
        print(orchestrator.llm.discovery.discover_all() + "\n")
    elif not cfg.get_configured_provider_names():
        print(f"{ui.YELLOW}⚠️ No API keys set yet. Use `/key` anytime to add one.{ui.RESET}\n")


def _help_text(ui: TerminalUI) -> str:
    y, r = ui.YELLOW, ui.RESET
    return (
        f"\n{ui.BOLD}{ui.CYAN}📖 Kaiser AI v{__version__} Commands:{r}\n"
        f"  {y}/agents{r}                  - List all specialist agents & allowed tools\n"
        f"  {y}/tools{r}                   - List registered tools, permissions & timeouts\n"
        f"  {y}/plan <task>{r}             - Preview task decomposition & agent DAG plan\n"
        f"  {y}/tasks{r}                   - Show last executed orchestration plan\n"
        f"  {y}/history{r}                 - Show recent execution history from SQLite\n"
        f"  {y}/health{r}                  - Run Termux & system diagnostics (/diagnostics)\n"
        f"  {y}/memory{r}                  - View memory summary (or search/add/edit/delete/kb/reset)\n"
        f"    /memory search <q>     - Semantic TF-IDF search over memories & KB\n"
        f"    /memory add <rule>     - Save an approved permanent rule\n"
        f"    /memory edit <id> <t>  - Update a memory entry by ID\n"
        f"    /memory delete <id>    - Delete a memory entry by ID\n"
        f"    /memory kb <file>      - Index a text/markdown file into knowledge base\n"
        f"    /memory reset          - Reset memory to default template\n"
        f"  {y}/remember <rule>{r}         - Shortcut for `/memory add <rule>`\n"
        f"  {y}/forget{r}                  - Shortcut for `/memory reset`\n"
        f"  {y}/discover{r}                - Auto-discover live free models from providers\n"
        f"  {y}/key{r}                     - Add/update API keys securely (hidden input)\n"
        f"  {y}/usage{r}                   - Show tokens, requests, latency & est. cost\n"
        f"  {y}/servers{r} | {y}/stopservers{r}  - Manage background local web servers\n"
        f"  {y}/stream{r}                  - Toggle streaming output ON/OFF\n"
        f"  {y}/marathon{r}                - Toggle deep build mode (45 steps)\n"
        f"  {y}/auto | /heavy | /light{r}  - Set model tier routing mode\n"
        f"  {y}/access{r}                  - Toggle Full Phone Access <-> Safe Workspace\n"
        f"  {y}/logs{r}                    - Toggle live background activity box\n"
        f"  {y}/status{r}                  - Show system status banner\n"
        f"  {y}/clear{r}                   - Clear chat session (long-term memory preserved)\n"
        f"  {y}exit{r}                     - Exit Kaiser AI\n"
    )


def _handle_memory_cmd(args: str, orchestrator: MasterOrchestrator, ui: TerminalUI) -> None:
    sub = args.strip()
    mem = orchestrator.memory
    if not sub:
        items = mem.list_memories(limit=30)
        if not items:
            print("No memories stored yet.")
            return
        print(f"\n{ui.BOLD}{ui.MAGENTA}🧠 Stored Memories ({mem.count_rules()} total, showing up to 30):{ui.RESET}")
        for m in items:
            print(f"  [#{m['id']:>3} | {m['section']:<11}] {m['content']}")
        return

    parts = sub.split(None, 1)
    action = parts[0].lower()
    rest = parts[1].strip() if len(parts) > 1 else ""

    if action == "search":
        hits = mem.search_memories(rest, top_k=8)
        kb = mem.search_knowledge(rest, top_k=4)
        if not hits and not kb:
            print(f"No matches for '{rest}'.")
            return
        for h in hits:
            print(f"  [#{h['id']:>3} | {h['section']:<11} | score={h.get('score', 0)}] {h['content']}")
        for k in kb:
            print(f"  [KB  | {k['title']} | score={k.get('score', 0)}] {k['chunk'][:140].replace(chr(10), ' ')}")
    elif action == "add":
        if mem.add_rule(rest, section="rules"):
            print(f"{ui.GREEN}✅ Saved to persistent memory.{ui.RESET}")
        else:
            print(f"{ui.YELLOW}⚠️ Entry already exists or is too short.{ui.RESET}")
    elif action == "edit":
        ep = rest.split(None, 1)
        if len(ep) < 2 or not ep[0].isdigit():
            print("Usage: /memory edit <id> <new text>")
            return
        ok = mem.edit_memory(int(ep[0]), ep[1])
        print(f"{ui.GREEN}✅ Updated.{ui.RESET}" if ok else f"{ui.RED}Could not update #{ep[0]}.{ui.RESET}")
    elif action == "delete":
        if not rest.isdigit():
            print("Usage: /memory delete <id>")
            return
        ok = mem.delete_memory(int(rest))
        print(f"{ui.GREEN}✅ Deleted #{rest}.{ui.RESET}" if ok else f"{ui.RED}Memory #{rest} not found.{ui.RESET}")
    elif action == "kb":
        target = Path(rest).expanduser()
        if not target.is_file():
            print(f"{ui.RED}File not found: {target}{ui.RESET}")
            return
        count = mem.index_knowledge(str(target), target.read_text(encoding="utf-8", errors="replace"), title=target.name)
        print(f"{ui.GREEN}✅ Indexed {count} knowledge chunk(s) from `{target.name}`.{ui.RESET}")
    elif action == "reset":
        ans = input(f"{ui.RED}Reset memory database & template? (y/N): {ui.RESET}").strip().lower()
        if ans == "y":
            mem.reset_memory()
            print(f"{ui.GREEN}✅ Memory reset to default template.{ui.RESET}")
    else:
        print("Unknown /memory subcommand. Use: search, add, edit, delete, kb, reset.")


def build_runtime(base_dir: Path | None = None) -> tuple[MasterOrchestrator, TerminalUI, logging.Logger]:
    cfg = KaiserConfig.from_env(base_dir=base_dir)
    cfg.ensure_dirs()
    logger = setup_logging(cfg.run_log_file, masker=cfg.mask_secrets)
    events = EventBus()
    ui = TerminalUI(masker=cfg.mask_secrets, show_process_logs=True)

    def _log_listener(event) -> None:
        lvl = {"error": logging.ERROR, "warn": logging.WARNING, "debug": logging.DEBUG}.get(event.level, logging.INFO)
        logger.log(lvl, f"[{event.tag}] {event.message}", extra={"event": event.kind, "meta": event.meta})

    events.subscribe(_log_listener)
    events.subscribe(ui.handle_event)

    def _confirm(msg: str) -> bool:
        ui.end_process_block()
        return _default_confirm(msg)

    orchestrator = MasterOrchestrator(config=cfg, events=events, confirm_callback=_confirm)
    return orchestrator, ui, logger


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kaiser", description="Kaiser AI v3.1 Multi-Agent Termux Orchestrator")
    parser.add_argument("--version", action="version", version=f"Kaiser AI {__version__}")
    parser.add_argument("--once", type=str, default="", help="Run a single task non-interactively and exit.")
    parser.add_argument("--health", action="store_true", help="Print system diagnostics and exit.")
    parser.add_argument("--eval", action="store_true", help="Run 10-category offline evaluation & performance profile.")
    parser.add_argument("--safe", action="store_true", help="Force Safe Workspace Mode for this session.")
    args = parser.parse_args(argv)

    if args.eval:
        import json
        from kaiser.eval.benchmark import run_benchmark_suite, run_performance_profile
        rep = run_benchmark_suite()
        prof = run_performance_profile()
        print(json.dumps({"benchmark": rep.to_dict()["mode_summary"], "retrieval": rep.retrieval_metrics, "profile": prof}, indent=2))
        return 0

    orchestrator, ui, _ = build_runtime()
    if args.safe:
        orchestrator.config.allow_full_phone_access = False

    if args.health:
        print(run_diagnostics(orchestrator))
        orchestrator.memory.close()
        return 0

    if args.once:
        try:
            report = orchestrator.run(args.once)
            ui.print_reply(
                reply_text=report.reply,
                agents_used=[r.agent_name for r in report.results],
                provider=report.provider,
                model=report.model,
                tier=report.tier,
                elapsed_sec=report.elapsed_seconds,
                tools_used=report.tools_used,
                tokens=report.input_tokens + report.output_tokens,
            )
            return 0 if not report.cancelled else 130
        finally:
            orchestrator.memory.close()

    tier_mode = "auto"
    marathon_mode = False
    streaming_on = orchestrator.config.enable_streaming

    _interactive_key_setup(orchestrator, ui, force=False)
    ui.print_banner(
        version=__version__,
        workspace=str(orchestrator.config.workspace_dir),
        providers=orchestrator.config.get_configured_provider_names(),
        full_access=orchestrator.config.allow_full_phone_access,
        tier_mode=tier_mode,
        marathon=marathon_mode,
        streaming=streaming_on,
        agents_count=len(orchestrator.agents.names()),
        tools_count=len(orchestrator.tools.names()),
        memories_count=orchestrator.memory.count_rules(),
        session_turns=len(orchestrator.conversation),
    )

    if orchestrator.conversation:
        print(
            f"{ui.DIM}{ui.MAGENTA}🧠 Restored session ({len(orchestrator.conversation)} messages).{ui.RESET}"
        )

    try:
        while True:
            badge = f"{'M:' if marathon_mode else ''}{tier_mode}"
            try:
                task = input(f"\n{ui.BOLD}{ui.BLUE}You ({badge}) ❯ {ui.RESET}").strip()
            except (KeyboardInterrupt, EOFError):
                print(f"\n{ui.CYAN}👋 Goodbye! Memory & session saved.{ui.RESET}")
                break

            if not task:
                continue
            cmd = task.lower()

            if cmd in ("exit", "quit", "/exit"):
                print(f"{ui.CYAN}👋 Goodbye! Memory & session saved.{ui.RESET}")
                break
            if cmd == "/help":
                print(_help_text(ui))
                continue
            if cmd == "/agents":
                print(f"\n{ui.BOLD}{ui.CYAN}🤖 Registered Specialist Agents:{ui.RESET}")
                for row in orchestrator.agents.capability_matrix():
                    tools = ", ".join(row["tools"]) if row["tools"] else "none"
                    print(f"  • {ui.YELLOW}{row['name']:<14}{ui.RESET} [{row['tier']}] {row['role']}")
                    print(f"      tools: {tools}")
                continue
            if cmd == "/tools":
                print(f"\n{ui.BOLD}{ui.CYAN}🛠 Registered Tools ({len(orchestrator.tools.names())}):{ui.RESET}")
                for spec in orchestrator.tools.list_specs():
                    gate = " [CONFIRM]" if spec.requires_confirmation else ""
                    print(f"  • {ui.YELLOW}{spec.name:<15}{ui.RESET} ({spec.permission}, {spec.timeout_seconds}s){gate} — {spec.description}")
                continue
            if cmd.startswith("/plan "):
                goal = task[6:].strip()
                plan = orchestrator.preview_plan(goal, use_llm=False)
                print(f"\n{ui.BOLD}{ui.CYAN}📋 Plan ({plan.complexity.value.upper()}):{ui.RESET} {plan.rationale}")
                for t in plan.subtasks:
                    deps = f" (after {', '.join(t.depends_on)})" if t.depends_on else ""
                    print(f"  • [{t.id}] {t.agent_name}: {t.title}{deps}")
                continue
            if cmd == "/tasks":
                if not orchestrator.last_plan:
                    print("No orchestration plan executed in this session yet.")
                else:
                    p = orchestrator.last_plan
                    print(f"\n📋 Last Plan ({p.plan_id}): {p.rationale}")
                    for t in p.subtasks:
                        print(f"  • [{t.status.value.upper():<9}] {t.agent_name:<13} — {t.title}")
                continue
            if cmd.startswith("/task"):
                from kaiser.core.task_manager import TaskManager
                tm = TaskManager(orchestrator)
                t_parts = task.split(None, 2)
                sub_cmd = t_parts[1].lower() if len(t_parts) > 1 else "list"
                arg = t_parts[2].strip() if len(t_parts) > 2 else ""
                if sub_cmd == "create" and arg:
                    created = tm.create_task(arg)
                    print(f"{ui.GREEN}✅ Created task `{created['task_id']}` ({len(created.get('subtasks', []))} subtasks){ui.RESET}")
                elif sub_cmd == "list":
                    rows = tm.list_tasks(limit=15)
                    if not rows:
                        print("No persistent managed tasks yet. Use `/task create <goal>`.")
                    for r in rows:
                        pct = int(float(r["progress"]) * 100)
                        print(f"  • [{r['status']:<9}] {r['task_id']} ({pct:>3}%) — {r['title']}")
                elif sub_cmd in ("run", "resume") and arg:
                    res = tm.run_task(arg, resume=(sub_cmd == "resume"))
                    print(f"Task `{arg}` -> {res.get('status')} ({int(float(res.get('progress', 0)) * 100)}%)")
                elif sub_cmd == "cancel" and arg:
                    ok = tm.cancel_task(arg)
                    print(f"Cancelled `{arg}`." if ok else f"Task `{arg}` not found.")
                elif sub_cmd == "status" and arg:
                    data = tm.get_task(arg)
                    if not data:
                        print(f"Task `{arg}` not found.")
                    else:
                        print(f"Task `{data['task_id']}` [{data['status']}] {int(float(data['progress']) * 100)}%: {data['title']}")
                        for st in data.get("subtasks", []):
                            print(f"  - [{st['status']:<9}] {st['subtask_id']} ({st['agent_name']}): {st['title']}")
                else:
                    print("Usage: /task <create|list|run|resume|cancel|status> [id or goal]")
                continue
            if cmd == "/mcp":
                mcp_cfg = orchestrator.config.base_dir / "mcp_servers.json"
                print(f"MCP plugins are opt-in (disabled by default for Termux efficiency).")
                print(f"Config path: {mcp_cfg} ({'found' if mcp_cfg.is_file() else 'not configured'})")
                continue
            if cmd == "/eval":
                import json
                from kaiser.eval.benchmark import run_benchmark_suite, run_performance_profile
                print("Running 10-category offline benchmark & profiler...")
                rep = run_benchmark_suite()
                prof = run_performance_profile()
                print(json.dumps({"benchmark": rep.to_dict()["mode_summary"], "retrieval": rep.retrieval_metrics, "profile": prof}, indent=2))
                continue
            if cmd == "/history":
                runs = orchestrator.memory.store.list_executions(limit=12)
                if not runs:
                    print("No execution history recorded yet.")
                else:
                    print(f"\n{ui.BOLD}{ui.CYAN}📜 Recent Execution History:{ui.RESET}")
                    for r in runs:
                        ag = ",".join(r["agents_used"])
                        print(f"  • [{r['status']:<9}] {r['created_at']} | {ag} | {r['elapsed_seconds']}s | {r['request'][:50]}")
                continue
            if cmd in ("/health", "/diagnostics"):
                print("\n" + run_diagnostics(orchestrator))
                continue
            if cmd == "/discover":
                print("\n" + orchestrator.llm.discovery.discover_all())
                orchestrator.llm.cooldowns.clear()
                continue
            if cmd == "/key":
                _interactive_key_setup(orchestrator, ui, force=True)
                continue
            if cmd == "/usage":
                print("\n" + orchestrator.llm.usage.format_summary())
                continue
            if cmd == "/memory":
                _handle_memory_cmd("", orchestrator, ui)
                continue
            if cmd.startswith("/memory "):
                _handle_memory_cmd(task[8:], orchestrator, ui)
                continue
            if cmd.startswith("/remember "):
                _handle_memory_cmd("add " + task[10:], orchestrator, ui)
                continue
            if cmd == "/forget":
                _handle_memory_cmd("reset", orchestrator, ui)
                continue
            if cmd == "/servers":
                print("\n" + list_active_servers_text(orchestrator.config))
                continue
            if cmd == "/stopservers":
                print(stop_servers_action(orchestrator.config, pid=0))
                continue
            if cmd == "/stream":
                streaming_on = not streaming_on
                print(f"{ui.GREEN}✅ Streaming output: {'ON' if streaming_on else 'OFF'}{ui.RESET}")
                continue
            if cmd == "/marathon":
                marathon_mode = not marathon_mode
                steps = orchestrator.config.marathon_max_steps if marathon_mode else orchestrator.config.normal_max_steps
                print(f"{ui.GREEN}✅ Marathon Mode: {'ON' if marathon_mode else 'OFF'} ({steps} max steps){ui.RESET}")
                continue
            if cmd in ("/auto", "/heavy", "/light"):
                tier_mode = cmd[1:]
                print(f"{ui.GREEN}✅ Tier mode set to: {tier_mode.upper()}{ui.RESET}")
                continue
            if cmd == "/access":
                orchestrator.config.allow_full_phone_access = not orchestrator.config.allow_full_phone_access
                val = "true" if orchestrator.config.allow_full_phone_access else "false"
                orchestrator.config.update_env_values({"ALLOW_FULL_PHONE_ACCESS": val})
                print(f"{ui.GREEN}✅ Access Mode: {'FULL PHONE + TERMUX' if orchestrator.config.allow_full_phone_access else 'SAFE WORKSPACE ONLY'}{ui.RESET}")
                continue
            if cmd == "/logs":
                ui.show_process_logs = not ui.show_process_logs
                print(f"{ui.GREEN}✅ Live Activity Logs: {'ON' if ui.show_process_logs else 'OFF'}{ui.RESET}")
                continue
            if cmd == "/status":
                ui.print_banner(
                    version=__version__,
                    workspace=str(orchestrator.config.workspace_dir),
                    providers=orchestrator.config.get_configured_provider_names(),
                    full_access=orchestrator.config.allow_full_phone_access,
                    tier_mode=tier_mode,
                    marathon=marathon_mode,
                    streaming=streaming_on,
                    agents_count=len(orchestrator.agents.names()),
                    tools_count=len(orchestrator.tools.names()),
                    memories_count=orchestrator.memory.count_rules(),
                    session_turns=len(orchestrator.conversation),
                )
                continue
            if cmd == "/clear":
                orchestrator.clear_history()
                print(f"{ui.GREEN}✅ Session cleared (persistent memory preserved).{ui.RESET}")
                continue

            try:
                stream_cb = ui.stream_chunk if streaming_on else None
                report = orchestrator.run(
                    task,
                    forced_tier=tier_mode,
                    marathon_mode=marathon_mode,
                    on_stream=stream_cb,
                )
                if not ui.end_stream():
                    ui.print_reply(
                        reply_text=report.reply,
                        agents_used=[r.agent_name for r in report.results],
                        provider=report.provider,
                        model=report.model,
                        tier=report.tier,
                        elapsed_sec=report.elapsed_seconds,
                        tools_used=report.tools_used,
                        tokens=report.input_tokens + report.output_tokens,
                    )
            except KeyboardInterrupt:
                ui.end_stream()
                ui.end_process_block()
                print(f"\n{ui.YELLOW}⏹ Task interrupted (Ctrl+C). Kaiser is still ready!{ui.RESET}")
            except Exception as err:
                ui.end_stream()
                ui.print_error("Task execution error", str(err))
    finally:
        orchestrator.memory.close()

    return 0
