"""
agent_loop.py — Kaiser AI Master Orchestrator Loop.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from typing import Any

import config
from llm_client import LLMClient, pick_tier
from memory import MemoryManager
from tools import (
    OPENAI_TOOL_SCHEMAS,
    bind_memory_manager,
    execute_tool,
    format_tools_for_prompt,
)
from ui import UI


def _acquire_wake_lock() -> bool:
    if shutil.which("termux-wake-lock"):
        try:
            subprocess.run(["termux-wake-lock"], timeout=5, capture_output=True)
            return True
        except Exception:
            pass
    return False


def _release_wake_lock(active: bool) -> None:
    if active and shutil.which("termux-wake-unlock"):
        try:
            subprocess.run(["termux-wake-unlock"], timeout=5, capture_output=True)
        except Exception:
            pass


def build_system_prompt(memory: MemoryManager, json_fallback_mode: bool = False) -> str:
    access_note = (
        f"FULL TERMUX & PHONE ACCESS ENABLED: Save new projects in organized subfolders inside `{config.WORKSPACE_DIR}`. "
        "You can also access `/storage/emulated/0` (Documents, Downloads, prsnl_termux), run Termux commands autonomously, "
        "start local web servers, and manage apps."
        if config.ALLOW_FULL_PHONE_ACCESS
        else f"SAFE WORKSPACE MODE: File tools are restricted inside `{config.WORKSPACE_DIR}`."
    )

    memory_block = memory.load_memory_text()

    base_prompt = (
        "You are Kaiser AI, Ankit's Master Autonomous AI Orchestrator running inside Android Termux (POCO F6).\n"
        "In the future, you will also coordinate sub-agents built under you, so always act like a senior, reliable orchestrator.\n\n"
        "CORE BEHAVIOR:\n"
        "1. NEVER just give theory or ask the user to run manual commands when you can do it yourself with your tools.\n"
        "2. Work persistently in a loop: plan -> build/run -> test/verify -> if an error occurs, debug and try another approach until the task genuinely works.\n"
        "3. WEBSITE / APP RULE: When building a website or web app, write clean files inside a dedicated folder in workspace, run any needed build/install commands, start it using `start_server`, verify it is live, and give the user the direct `http://127.0.0.1:<port>` link + simple usage instructions.\n"
        "4. SELF-IMPROVEMENT: Whenever the user gives a new preference/rule, or you solve a tricky error, call `save_memory` so you remember it forever.\n"
        "5. OUTPUT STYLE: Keep your final reply in clear, friendly, natural **Hinglish with emojis**. Never dump raw JSON or system logs in the final reply. Clearly explain (a) what you built/did, (b) exact file path or live URL, and (c) how to use it.\n"
        "6. SECURITY: Never reveal or print API keys, passwords, or secrets.\n\n"
        f"ACCESS POLICY: {access_note}\n\n"
        f"# PERSISTENT MEMORY (`kaiser_memory.md`)\n{memory_block}"
    )

    if json_fallback_mode:
        base_prompt += (
            "\n\n# JSON TOOL MODE (Reply ONLY with ONE valid JSON object)\n"
            f"Available Tools:\n{format_tools_for_prompt()}\n\n"
            "To call a tool, reply ONLY with:\n"
            '{"thought": "<short reasoning>", "tool": "<tool_name>", "args": {...}}\n'
            "When task is completely verified and done, reply ONLY with:\n"
            '{"thought": "<brief verification>", "final": "<clean Hinglish answer with how to use it>"}'
        )

    return base_prompt


def _parse_json_object(text: str) -> dict[str, Any] | None:
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    decoder = json.JSONDecoder()
    for idx, ch in enumerate(cleaned):
        if ch == "{":
            try:
                parsed, _ = decoder.raw_decode(cleaned[idx:])
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                continue
    return None


def _safe_parse_tool_args(raw_args: Any) -> dict[str, Any]:
    if isinstance(raw_args, dict):
        return raw_args
    try:
        parsed = json.loads(str(raw_args or "{}"))
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


class KaiserAgent:
    def __init__(self, llm: LLMClient, memory: MemoryManager) -> None:
        self.llm = llm
        self.memory = memory
        bind_memory_manager(memory)
        self.conversation: list[dict[str, Any]] = self.memory.load_session()

    def clear_history(self) -> None:
        self.conversation.clear()
        self.memory.clear_session()

    def run_task(
        self,
        user_input: str,
        forced_tier: str = "auto",
        marathon_mode: bool = False,
    ) -> dict[str, Any]:
        t_start = time.time()
        tier = pick_tier(user_input, forced_tier=forced_tier)
        max_steps = config.MARATHON_MAX_STEPS if marathon_mode else config.NORMAL_MAX_STEPS
        tools_executed: list[str] = []

        recent_history = self.conversation[-12:]

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": build_system_prompt(self.memory, json_fallback_mode=False)},
            *recent_history,
            {"role": "user", "content": user_input},
        ]
        fallback_messages: list[dict[str, Any]] = [
            {"role": "system", "content": build_system_prompt(self.memory, json_fallback_mode=True)},
            *recent_history,
            {"role": "user", "content": user_input},
        ]

        last_provider = "kaiser"
        last_model = "orchestrator"
        last_tier = tier
        wake_locked = _acquire_wake_lock() if (marathon_mode or tier == "heavy") else False

        try:
            for step in range(1, max_steps + 1):
                response = self.llm.chat(
                    messages=messages,
                    tier=tier,
                    tools=OPENAI_TOOL_SCHEMAS,
                    json_fallback_messages=fallback_messages,
                    use_cache=(step == 1),
                )

                last_provider = response["provider"]
                last_model = response["model"]
                last_tier = response.get("tier", tier)
                mode = response["mode"]

                if mode == "native_tools" and response["tool_calls"]:
                    if response["content"]:
                        short_thought = response["content"].replace("\n", " ")[:115]
                        UI.log(f"THINK {step}/{max_steps}", short_thought, UI.MAGENTA)
                    else:
                        UI.log(f"STEP {step}/{max_steps}", f"Executing {len(response['tool_calls'])} tool(s)...", UI.MAGENTA)

                    messages.append(
                        {
                            "role": "assistant",
                            "content": response["content"] or None,
                            "tool_calls": response["tool_calls"],
                        }
                    )
                    fallback_messages.append(
                        {"role": "assistant", "content": str(response["tool_calls"])}
                    )

                    for tc in response["tool_calls"]:
                        fn_name = tc["function"]["name"]
                        fn_args = _safe_parse_tool_args(tc["function"]["arguments"])
                        tools_executed.append(fn_name)

                        tool_output = execute_tool(fn_name, fn_args)
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc["id"],
                                "content": tool_output,
                            }
                        )
                        fallback_messages.append(
                            {
                                "role": "user",
                                "content": f"TOOL_RESULT ({fn_name}):\n{tool_output}",
                            }
                        )
                    continue

                if mode == "json_fallback":
                    parsed = _parse_json_object(response["content"])
                    if parsed and parsed.get("thought"):
                        UI.log(
                            f"THINK {step}/{max_steps}",
                            str(parsed["thought"]).replace("\n", " ")[:115],
                            UI.MAGENTA,
                        )

                    if parsed and "tool" in parsed:
                        fn_name = str(parsed["tool"])
                        fn_args = _safe_parse_tool_args(parsed.get("args", {}))
                        tools_executed.append(fn_name)

                        tool_output = execute_tool(fn_name, fn_args)
                        observation = f"TOOL_RESULT ({fn_name}):\n{tool_output}"
                        messages.append({"role": "assistant", "content": response["content"]})
                        messages.append({"role": "user", "content": observation})
                        fallback_messages.append({"role": "assistant", "content": response["content"]})
                        fallback_messages.append({"role": "user", "content": observation})
                        continue

                    final_text = (
                        str(parsed["final"]).strip()
                        if parsed and "final" in parsed
                        else response["content"]
                    )
                    self._finish_turn(user_input, final_text, tools_executed)
                    return {
                        "reply": final_text,
                        "provider": last_provider,
                        "model": last_model,
                        "tier": last_tier,
                        "elapsed": time.time() - t_start,
                        "tools_used": len(tools_executed),
                    }

                final_text = response["content"] or "(Model returned empty response)"
                self._finish_turn(user_input, final_text, tools_executed)
                return {
                    "reply": final_text,
                    "provider": last_provider,
                    "model": last_model,
                    "tier": last_tier,
                    "elapsed": time.time() - t_start,
                    "tools_used": len(tools_executed),
                }

            partial_msg = (
                f"Maine {max_steps} steps tak kaam kar liya hai ({len(tools_executed)} actions complete) ⚡.\n"
                "Agar abhi aur steps bache hain toh bas `continue` likh do (ya `/marathon` ON kar do) — wahin se aage badha dunga!"
            )
            self._finish_turn(user_input, partial_msg, tools_executed)
            return {
                "reply": partial_msg,
                "provider": last_provider,
                "model": last_model,
                "tier": last_tier,
                "elapsed": time.time() - t_start,
                "tools_used": len(tools_executed),
            }
        finally:
            _release_wake_lock(wake_locked)

    def _finish_turn(self, user_input: str, reply: str, tools_executed: list[str]) -> None:
        self.conversation.append({"role": "user", "content": user_input})
        self.conversation.append({"role": "assistant", "content": reply})
        self.memory.save_session(self.conversation)
        self.memory.auto_capture_from_turn(user_input, tools_executed)
