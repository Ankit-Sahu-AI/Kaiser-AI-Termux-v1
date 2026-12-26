"""Termux-optimized ANSI terminal UI decoupled from core logic via EventBus."""

from __future__ import annotations

import os
import re
import shutil
import sys
import threading
from typing import Callable

from kaiser.core.events import Event


class TerminalUI:
    def __init__(
        self,
        masker: Callable[[str], str] | None = None,
        show_process_logs: bool = True,
        use_color: bool | None = None,
    ) -> None:
        self._masker = masker or (lambda s: s)
        self.show_process_logs = show_process_logs
        self._lock = threading.Lock()
        self._log_block_open = False
        self._streaming_open = False

        if use_color is None:
            no_color = bool(os.getenv("NO_COLOR", "").strip())
            use_color = (not no_color) and sys.stdout.isatty()
        self.use_color = use_color

        self.RESET = "\033[0m" if use_color else ""
        self.BOLD = "\033[1m" if use_color else ""
        self.DIM = "\033[2m" if use_color else ""
        self.GRAY = "\033[90m" if use_color else ""
        self.WHITE = "\033[97m" if use_color else ""
        self.CYAN = "\033[96m" if use_color else ""
        self.GREEN = "\033[92m" if use_color else ""
        self.YELLOW = "\033[93m" if use_color else ""
        self.RED = "\033[91m" if use_color else ""
        self.MAGENTA = "\033[95m" if use_color else ""
        self.BLUE = "\033[94m" if use_color else ""

    def width(self) -> int:
        try:
            cols = shutil.get_terminal_size((64, 24)).columns
        except Exception:
            cols = 64
        return max(44, min(cols - 2, 88))

    def _level_color(self, level: str) -> str:
        return {
            "success": self.GREEN,
            "warn": self.YELLOW,
            "error": self.RED,
            "debug": self.GRAY,
        }.get(level, self.CYAN)

    def start_process_block(self) -> None:
        if not self.show_process_logs or self._log_block_open:
            return
        title = " ⚡ Kaiser Activity "
        bar = "─" * max(4, self.width() - len(title) - 3)
        print(f"\n{self.DIM}{self.GRAY}┌─{title}{bar}{self.RESET}", flush=True)
        self._log_block_open = True

    def end_process_block(self) -> None:
        with self._lock:
            if not self._log_block_open:
                return
            bar = "─" * (self.width() - 1)
            print(f"{self.DIM}{self.GRAY}└{bar}{self.RESET}", flush=True)
            self._log_block_open = False

    def handle_event(self, event: Event) -> None:
        if not self.show_process_logs:
            return
        with self._lock:
            self.start_process_block()
            msg = self._masker(event.message).replace("\n", " ")
            if len(msg) > 120:
                msg = msg[:117] + "..."
            color = self._level_color(event.level)
            prefix = "🛠 " if event.kind == "tool" else ("🤖 " if event.kind in ("agent_start", "agent_end") else "")
            print(
                f"{self.DIM}{self.GRAY}│ {self.RESET}"
                f"{self.DIM}{color}[{event.tag}]{self.RESET} "
                f"{prefix}{self.DIM}{self.WHITE}{msg}{self.RESET}",
                flush=True,
            )

    def stream_chunk(self, chunk: str) -> None:
        with self._lock:
            if self._log_block_open:
                bar = "─" * (self.width() - 1)
                print(f"{self.DIM}{self.GRAY}└{bar}{self.RESET}", flush=True)
                self._log_block_open = False
            if not self._streaming_open:
                print(f"\n{self.BOLD}{self.GREEN}╭─ Streaming ─────────────────────────{self.RESET}\n", flush=True)
                self._streaming_open = True
            print(self._masker(chunk), end="", flush=True)

    def end_stream(self) -> bool:
        with self._lock:
            if not self._streaming_open:
                return False
            self._streaming_open = False
            print(f"\n\n{self.DIM}{self.GREEN}╰{'─' * (self.width() - 1)}{self.RESET}", flush=True)
            return True

    def render_markdown(self, text: str) -> str:
        out: list[str] = []
        in_code = False
        w = self.width()
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("```"):
                lang = stripped[3:].strip()
                if not in_code:
                    in_code = True
                    label = f" {lang} " if lang else ""
                    bar = "─" * max(6, w - len(label) - 8)
                    out.append(f"{self.DIM}{self.CYAN}┌──{label}{bar}{self.RESET}")
                else:
                    in_code = False
                    out.append(f"{self.DIM}{self.CYAN}└{'─' * max(10, w - 5)}{self.RESET}")
                continue
            if in_code:
                out.append(f"{self.DIM}{self.CYAN}│{self.RESET} {self.GREEN}{line}{self.RESET}")
                continue
            heading = re.match(r"^(#{1,3})\s+(.*)$", stripped)
            if heading:
                out.append(f"{self.BOLD}{self.CYAN}{heading.group(2)}{self.RESET}")
                continue
            formatted = re.sub(
                r"`([^`]+)`",
                lambda m: f"{self.YELLOW}{m.group(1)}{self.RESET}{self.WHITE}",
                line,
            )
            formatted = re.sub(
                r"\*\*([^*]+)\*\*",
                lambda m: f"{self.BOLD}{self.WHITE}{m.group(1)}{self.RESET}{self.WHITE}",
                formatted,
            )
            formatted = re.sub(
                r"^(\s*)[-*]\s+",
                rf"\1{self.CYAN}•{self.RESET}{self.WHITE} ",
                formatted,
            )
            out.append(f"{self.WHITE}{formatted}{self.RESET}")
        return "\n".join(out)

    def print_banner(
        self,
        version: str,
        workspace: str,
        providers: list[str],
        full_access: bool,
        tier_mode: str,
        marathon: bool,
        streaming: bool,
        agents_count: int,
        tools_count: int,
        memories_count: int,
        session_turns: int,
    ) -> None:
        w = self.width()
        prov_str = ", ".join(providers) if providers else "NONE (run /key)"
        access_str = "FULL PHONE + TERMUX" if full_access else "SAFE WORKSPACE ONLY"
        print(f"{self.BOLD}{self.CYAN}{'━' * w}{self.RESET}")
        print(f"{self.BOLD}{self.CYAN}  ⚡ KAISER AI v{version} — Autonomous Multi-Agent Orchestrator{self.RESET}")
        print(f"{self.BOLD}{self.CYAN}{'━' * w}{self.RESET}")
        print(f"{self.DIM}{self.GRAY}Workspace : {workspace}{self.RESET}")
        print(f"{self.DIM}{self.GRAY}Access    : {access_str}{self.RESET}")
        print(f"{self.DIM}{self.GRAY}Providers : {prov_str}{self.RESET}")
        print(
            f"{self.DIM}{self.GRAY}System    : {agents_count} agents | {tools_count} tools | "
            f"{memories_count} memories | {session_turns} session msgs{self.RESET}"
        )
        print(
            f"{self.DIM}{self.GRAY}Mode      : {tier_mode.upper()} | Marathon: {'ON' if marathon else 'OFF'} | "
            f"Stream: {'ON' if streaming else 'OFF'}{self.RESET}"
        )
        print(
            f"{self.DIM}{self.GRAY}Commands  : /agents /tools /plan /memory /health /discover /key /help{self.RESET}"
        )

    def print_reply(
        self,
        reply_text: str,
        agents_used: list[str],
        provider: str,
        model: str,
        tier: str,
        elapsed_sec: float,
        tools_used: int,
        tokens: int = 0,
    ) -> None:
        self.end_process_block()
        w = self.width()
        meta = [f"{','.join(agents_used)}", f"{provider}/{model}", tier.upper()]
        if tools_used:
            meta.append(f"{tools_used} tools")
        if tokens:
            meta.append(f"{tokens} tok")
        meta.append(f"{elapsed_sec:.1f}s")
        header = f" 🤖 Kaiser ({' · '.join(meta)}) "
        bar_len = max(3, w - len(header) - 3)
        print(f"\n{self.BOLD}{self.GREEN}╭─{header}{'─' * bar_len}{self.RESET}\n")
        print(self.render_markdown(self._masker(reply_text).strip()))
        print(f"\n{self.DIM}{self.GREEN}╰{'─' * (w - 1)}{self.RESET}")

    def print_error(self, title: str, details: str = "") -> None:
        self.end_process_block()
        print(f"\n{self.BOLD}{self.RED}✖ {self._masker(title)}{self.RESET}")
        if details:
            print(f"{self.DIM}{self.GRAY}{self._masker(details)}{self.RESET}")
