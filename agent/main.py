"""
main.py — Kaiser AI Master Orchestrator CLI (v2.1).
- Hidden API key entry via getpass() (screenshot-safe!) saved to `.env` (chmod 600)
- Live `/discover` command to refresh active free models across Gemini, Groq & OpenRouter
- Auto-resumes previous session & learned memory
"""

from __future__ import annotations

import getpass

import config
from agent_loop import KaiserAgent
from llm_client import LLMClient, discover_all_providers
from memory import MemoryManager
from tools import list_active_servers, stop_server
from ui import UI
from usage import UsageTracker


def interactive_key_setup(llm: LLMClient, force_prompt: bool = False) -> None:
    configured = config.get_configured_provider_names()
    if configured and not force_prompt:
        return

    print(f"\n{UI.BOLD}{UI.YELLOW}🔐 Kaiser AI API Key Setup (Hidden input -> saves to .env with chmod 600){UI.RESET}")
    print(f"{UI.DIM}{UI.GRAY}Keys screen par dikhengi nahi (screenshot-safe!). Paste karke Enter dabao; skip ke liye bas Enter.{UI.RESET}\n")

    updates: dict[str, str] = {}
    for prov in config.PROVIDERS:
        env_key = prov["env_key"]
        existing = config.get_valid_api_key(env_key)
        status = "already set — Enter to keep" if existing else "optional — Enter to skip"
        try:
            entered = getpass.getpass(f"  {env_key} ({status}): ").strip()
        except (KeyboardInterrupt, EOFError):
            print()
            break
        if entered:
            updates[env_key] = entered

    if updates:
        config.update_env_values(updates)
        llm.reset_clients()
        active = config.get_configured_provider_names()
        print(f"{UI.GREEN}✅ Saved! Active providers: {', '.join(active)}{UI.RESET}")
        print(f"{UI.DIM}{UI.GRAY}🔎 Live free models check kar raha hoon...{UI.RESET}")
        print(discover_all_providers() + "\n")
    elif not config.get_configured_provider_names():
        print(f"{UI.RED}⚠️  Abhi koi key set nahi hui. Jab ready ho tab `/key` likh kar add kar dena.{UI.RESET}\n")


def show_help() -> None:
    print(
        f"\n{UI.BOLD}{UI.CYAN}📖 Kaiser AI v2.1 Commands:{UI.RESET}\n"
        f"  {UI.YELLOW}/discover{UI.RESET}         - Saare providers ke live free models auto-discover & update karo\n"
        f"  {UI.YELLOW}/key{UI.RESET}              - Gemini / Groq / OpenRouter API keys safely add ya update karo\n"
        f"  {UI.YELLOW}/usage{UI.RESET}            - Aaj ki per-provider API requests dekho\n"
        f"  {UI.YELLOW}/memory{UI.RESET}           - `kaiser_memory.md` (learned rules & projects) dekho\n"
        f"  {UI.YELLOW}/remember <rule>{UI.RESET}  - Manually ek permanent rule memory me save karo\n"
        f"  {UI.YELLOW}/forget{UI.RESET}           - Memory ko default template par reset karo\n"
        f"  {UI.YELLOW}/servers{UI.RESET}          - Kaiser ke chalaye hue live localhost web servers dekho\n"
        f"  {UI.YELLOW}/stopservers{UI.RESET}      - Saare background web servers band karo\n"
        f"  {UI.YELLOW}/marathon{UI.RESET}         - Deep build mode ON/OFF (45 steps for big websites/apps)\n"
        f"  {UI.YELLOW}/auto|/heavy|/light{UI.RESET} - Model tier routing control karo\n"
        f"  {UI.YELLOW}/access{UI.RESET}           - Full Phone Access <-> Safe Workspace Mode toggle karo\n"
        f"  {UI.YELLOW}/logs{UI.RESET}             - Live background activity box ON/OFF toggle karo\n"
        f"  {UI.YELLOW}/status{UI.RESET}           - Current config, providers, memory & session status\n"
        f"  {UI.YELLOW}/clear{UI.RESET}            - Chat session clear karo (`kaiser_memory.md` safe rahega)\n"
        f"  {UI.YELLOW}exit{UI.RESET}              - Kaiser AI band karo\n"
    )


def main() -> None:
    usage_tracker = UsageTracker()
    memory_manager = MemoryManager()
    llm_client = LLMClient(usage_tracker)
    kaiser = KaiserAgent(llm_client, memory_manager)

    tier_mode = "auto"
    marathon_mode = False

    interactive_key_setup(llm_client, force_prompt=False)

    UI.print_banner(
        workspace=str(config.WORKSPACE_DIR),
        providers=config.get_configured_provider_names(),
        full_access=config.ALLOW_FULL_PHONE_ACCESS,
        tier_mode=tier_mode,
        marathon=marathon_mode,
        rules_count=memory_manager.count_rules(),
        session_turns=len(kaiser.conversation),
    )

    if kaiser.conversation:
        print(
            f"{UI.DIM}{UI.MAGENTA}🧠 Pichli session automatically restore ho gayi "
            f"({len(kaiser.conversation)} messages) — wahin se continue kar sakte ho!{UI.RESET}"
        )

    while True:
        badge = f"{'🏃' if marathon_mode else ''}{tier_mode}"
        try:
            task = input(f"\n{UI.BOLD}{UI.BLUE}You ({badge}) ❯ {UI.RESET}").strip()
        except (KeyboardInterrupt, EOFError):
            print(f"\n{UI.CYAN}👋 Kaiser AI band ho raha hai. Memory & session saved hain!{UI.RESET}")
            break

        if not task:
            continue

        cmd = task.lower()
        if cmd in ("exit", "quit", "/exit"):
            print(f"{UI.CYAN}👋 Kaiser AI band ho raha hai. Memory & session saved hain!{UI.RESET}")
            break

        if cmd == "/help":
            show_help()
            continue

        if cmd == "/discover":
            print("\n" + discover_all_providers())
            llm_client.cooldowns.clear()
            continue

        if cmd == "/key":
            interactive_key_setup(llm_client, force_prompt=True)
            continue

        if cmd == "/usage":
            print("\n" + usage_tracker.format_summary())
            continue

        if cmd == "/memory":
            print(f"\n{UI.BOLD}{UI.MAGENTA}📄 {config.MEMORY_FILE}{UI.RESET}\n")
            print(UI.render_markdown(memory_manager.load_memory_text(max_chars=12000)))
            continue

        if cmd.startswith("/remember "):
            note = task[10:].strip()
            if memory_manager.add_rule(note, section="rules"):
                print(f"{UI.GREEN}✅ Permanently saved to kaiser_memory.md!{UI.RESET}")
            else:
                print(f"{UI.YELLOW}⚠️ Rule pehle se saved hai ya bahut chhota tha.{UI.RESET}")
            continue

        if cmd == "/forget":
            ans = input(f"{UI.RED}kaiser_memory.md reset karna hai? (y/N): {UI.RESET}").strip().lower()
            if ans == "y":
                memory_manager.reset_memory()
                print(f"{UI.GREEN}✅ Memory default template par reset ho gayi.{UI.RESET}")
            continue

        if cmd == "/servers":
            print("\n" + list_active_servers())
            continue

        if cmd == "/stopservers":
            print(stop_server(0))
            continue

        if cmd == "/marathon":
            marathon_mode = not marathon_mode
            state = f"ON ({config.MARATHON_MAX_STEPS} steps)" if marathon_mode else f"OFF ({config.NORMAL_MAX_STEPS} steps)"
            print(f"{UI.GREEN}✅ Marathon Build Mode: {state}{UI.RESET}")
            continue

        if cmd in ("/auto", "/heavy", "/light"):
            tier_mode = cmd[1:]
            print(f"{UI.GREEN}✅ Tier mode set to: {tier_mode.upper()}{UI.RESET}")
            continue

        if cmd == "/access":
            config.ALLOW_FULL_PHONE_ACCESS = not config.ALLOW_FULL_PHONE_ACCESS
            config.update_env_values({"ALLOW_FULL_PHONE_ACCESS": "true" if config.ALLOW_FULL_PHONE_ACCESS else "false"})
            label = "FULL PHONE + TERMUX 🔓" if config.ALLOW_FULL_PHONE_ACCESS else "SAFE WORKSPACE ONLY 🔒"
            print(f"{UI.GREEN}✅ Access Mode updated: {label}{UI.RESET}")
            continue

        if cmd == "/logs":
            UI.show_process_logs = not UI.show_process_logs
            print(f"{UI.GREEN}✅ Live Background Activity Logs: {'ON' if UI.show_process_logs else 'OFF'}{UI.RESET}")
            continue

        if cmd == "/status":
            UI.print_banner(
                workspace=str(config.WORKSPACE_DIR),
                providers=config.get_configured_provider_names(),
                full_access=config.ALLOW_FULL_PHONE_ACCESS,
                tier_mode=tier_mode,
                marathon=marathon_mode,
                rules_count=memory_manager.count_rules(),
                session_turns=len(kaiser.conversation),
            )
            continue

        if cmd == "/clear":
            kaiser.clear_history()
            print(f"{UI.GREEN}✅ Chat session clear ho gayi (kaiser_memory.md safe hai).{UI.RESET}")
            continue

        try:
            result = kaiser.run_task(
                task,
                forced_tier=tier_mode,
                marathon_mode=marathon_mode,
            )
            UI.print_final_reply(
                reply_text=result["reply"],
                provider=result["provider"],
                model=result["model"],
                tier=result["tier"],
                elapsed_sec=result["elapsed"],
                tools_used=result["tools_used"],
            )
        except KeyboardInterrupt:
            UI.end_process_block()
            print(f"\n{UI.YELLOW}⏹ Task pause kar diya gaya (Ctrl+C). Kaiser abhi bhi alive hai!{UI.RESET}")
        except Exception as err:
            UI.print_error("Task execute karte waqt issue aaya", str(err))


if __name__ == "__main__":
    main()
