"""
ui.py — Kaiser AI ka clean, informative Termux Terminal UI & File Logger.
Background activity (model switching, auto-discovery, reasoning, tool calls) ko muted box me
aur final natural language answer ko clean highlighted box me render karta hai.
"""

from __future__ import annotations

import datetime
import re
import shutil

from config import RUN_LOG_FILE, mask_secrets


class UI:
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"

    GRAY = "\033[90m"
    WHITE = "\033[97m"
    CYAN = "\033[96m"
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    RED = "\033[91m"
    MAGENTA = "\033[95m"
    BLUE = "\033[94m"

    show_process_logs: bool = True
    _log_block_open: bool = False

    @staticmethod
    def width() -> int:
        try:
            cols = shutil.get_terminal_size((60, 24)).columns
        except Exception:
            cols = 60
        return max(42, min(cols - 2, 84))

    @staticmethod
    def _write_file_log(line: str) -> None:
        try:
            RUN_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            safe_line = mask_secrets(line)
            with RUN_LOG_FILE.open("a", encoding="utf-8") as f:
                f.write(f"[{ts}] {safe_line}\n")
        except OSError:
            pass

    @classmethod
    def start_process_block(cls) -> None:
        if not cls.show_process_logs or cls._log_block_open:
            return
        title = " ⚡ Kaiser Background Activity "
        bar = "─" * max(4, cls.width() - len(title) - 3)
        print(f"\n{cls.DIM}{cls.GRAY}┌─{title}{bar}{cls.RESET}", flush=True)
        cls._log_block_open = True

    @classmethod
    def end_process_block(cls) -> None:
        if not cls._log_block_open:
            return
        bar = "─" * (cls.width() - 1)
        print(f"{cls.DIM}{cls.GRAY}└{bar}{cls.RESET}", flush=True)
        cls._log_block_open = False

    @classmethod
    def log(cls, tag: str, msg: str, color: str | None = None) -> None:
        safe_msg = mask_secrets(msg)
        cls._write_file_log(f"[{tag}] {safe_msg}")
        if not cls.show_process_logs:
            return
        cls.start_process_block()
        tag_color = color or cls.GRAY
        print(
            f"{cls.DIM}{cls.GRAY}│ {cls.RESET}"
            f"{cls.DIM}{tag_color}[{tag}]{cls.RESET} "
            f"{cls.DIM}{cls.WHITE}{safe_msg}{cls.RESET}",
            flush=True,
        )

    @classmethod
    def log_tool(cls, icon: str, label: str, detail: str) -> None:
        safe_detail = mask_secrets(detail).replace("\n", " ")
        if len(safe_detail) > 120:
            safe_detail = safe_detail[:117] + "..."
        cls._write_file_log(f"[TOOL:{label}] {safe_detail}")
        if not cls.show_process_logs:
            return
        cls.start_process_block()
        print(
            f"{cls.DIM}{cls.GRAY}│  {icon} {cls.CYAN}{label:<7}{cls.RESET} "
            f"{cls.DIM}{cls.WHITE}{safe_detail}{cls.RESET}",
            flush=True,
        )

    @classmethod
    def render_markdown(cls, text: str) -> str:
        lines = text.splitlines()
        out: list[str] = []
        in_code = False

        for line in lines:
            stripped = line.strip()

            if stripped.startswith("```"):
                lang = stripped[3:].strip()
                if not in_code:
                    in_code = True
                    label = f" {lang} " if lang else ""
                    bar = "─" * max(6, cls.width() - len(label) - 8)
                    out.append(f"{cls.DIM}{cls.CYAN}┌──{label}{bar}{cls.RESET}")
                else:
                    in_code = False
                    out.append(f"{cls.DIM}{cls.CYAN}└{'─' * max(10, cls.width() - 5)}{cls.RESET}")
                continue

            if in_code:
                out.append(f"{cls.DIM}{cls.CYAN}│{cls.RESET} {cls.GREEN}{line}{cls.RESET}")
                continue

            heading = re.match(r"^(#{1,3})\s+(.*)$", stripped)
            if heading:
                out.append(f"{cls.BOLD}{cls.CYAN}{heading.group(2)}{cls.RESET}")
                continue

            formatted = re.sub(
                r"`([^`]+)`",
                lambda m: f"{cls.YELLOW}{m.group(1)}{cls.RESET}{cls.WHITE}",
                line,
            )
            formatted = re.sub(
                r"\*\*([^*]+)\*\*",
                lambda m: f"{cls.BOLD}{cls.WHITE}{m.group(1)}{cls.RESET}{cls.WHITE}",
                formatted,
            )
            formatted = re.sub(
                r"^(\s*)[-*]\s+",
                rf"\1{cls.CYAN}•{cls.RESET}{cls.WHITE} ",
                formatted,
            )
            out.append(f"{cls.WHITE}{formatted}{cls.RESET}")

        return "\n".join(out)

    @classmethod
    def print_final_reply(
        cls,
        reply_text: str,
        provider: str,
        model: str,
        tier: str,
        elapsed_sec: float | None = None,
        tools_used: int = 0,
    ) -> None:
        cls.end_process_block()
        w = cls.width()
        meta_parts = [f"{provider}/{model}", tier.upper()]
        if tools_used > 0:
            meta_parts.append(f"{tools_used} actions")
        if elapsed_sec is not None:
            meta_parts.append(f"{elapsed_sec:.1f}s")
        header = f" 🤖 Kaiser ({' · '.join(meta_parts)}) "
        bar_len = max(3, w - len(header) - 3)

        print(f"\n{cls.BOLD}{cls.GREEN}╭─{header}{'─' * bar_len}{cls.RESET}\n")
        print(cls.render_markdown(mask_secrets(reply_text).strip()))
        print(f"\n{cls.DIM}{cls.GREEN}╰{'─' * (w - 1)}{cls.RESET}")

    @classmethod
    def print_error(cls, title: str, details: str = "") -> None:
        cls.end_process_block()
        safe_title = mask_secrets(title)
        safe_details = mask_secrets(details)
        cls._write_file_log(f"[ERROR] {safe_title} | {safe_details}")
        print(f"\n{cls.BOLD}{cls.RED}✖ {safe_title}{cls.RESET}")
        if safe_details:
            print(f"{cls.DIM}{cls.GRAY}{safe_details}{cls.RESET}")

    @classmethod
    def print_banner(
        cls,
        workspace: str,
        providers: list[str],
        full_access: bool,
        tier_mode: str,
        marathon: bool,
        rules_count: int,
        session_turns: int,
    ) -> None:
        w = cls.width()
        prov_str = ", ".join(providers) if providers else "NONE (Setup needed)"
        access_str = "FULL PHONE + TERMUX 🔓" if full_access else "SAFE WORKSPACE ONLY 🔒"
        print(f"{cls.BOLD}{cls.CYAN}{'━' * w}{cls.RESET}")
        print(f"{cls.BOLD}{cls.CYAN}  ⚡ KAISER AI v2.1 — Master Termux Orchestrator{cls.RESET}")
        print(f"{cls.BOLD}{cls.CYAN}{'━' * w}{cls.RESET}")
        print(f"{cls.DIM}{cls.GRAY}Workspace : {workspace}{cls.RESET}")
        print(f"{cls.DIM}{cls.GRAY}Access    : {access_str}{cls.RESET}")
        print(f"{cls.DIM}{cls.GRAY}Providers : {prov_str}{cls.RESET}")
        print(
            f"{cls.DIM}{cls.GRAY}Mode      : {tier_mode.upper()} | Marathon: {'ON' if marathon else 'OFF'} | "
            f"Memory: {rules_count} rules | Session: {session_turns} msgs{cls.RESET}"
        )
        print(
            f"{cls.DIM}{cls.GRAY}Commands  : /discover /usage /memory /servers /marathon /key /help{cls.RESET}"
        )
