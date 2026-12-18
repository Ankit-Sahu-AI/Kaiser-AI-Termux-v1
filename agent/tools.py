"""
tools.py — Kaiser AI Master Orchestrator ki full skillset.
Includes:
- File & Code tools: read_file, write_file, edit_file, list_dir, search_files
- Execution tools: run_python (10s timeout), run_shell (autonomous Termux commands!), start_server, stop_server
- Web tools: web_search, web_fetch
- Android/Termux tools: manage_apps, termux_device
- Self-improvement tool: save_memory
"""

from __future__ import annotations

import html
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

import config
import requests
from memory import MemoryManager
from ui import UI

DANGEROUS_SHELL_PATTERNS: tuple[str, ...] = (
    r"rm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+(/\*?|~/?\*?|\$HOME/?\*?|/sdcard|/storage/emulated/0)\s*$",
    r"mkfs\.",
    r"dd\s+if=",
    r":\(\)\s*\{\s*:\|:\s*&\s*\};:",
    r"\b(shutdown|reboot|poweroff|su|sudo)\b",
)

BLOCKED_SYSTEM_PREFIXES: tuple[str, ...] = ("/system", "/proc", "/dev", "/etc", "/root")
MAX_READ_CHARS: int = 10000

_MEMORY_REF: MemoryManager | None = None


def bind_memory_manager(mem: MemoryManager) -> None:
    global _MEMORY_REF
    _MEMORY_REF = mem


def _resolve_path(raw_path: str, for_write: bool = False) -> Path:
    cleaned = (raw_path or ".").strip()
    workspace_root = config.WORKSPACE_DIR.resolve()

    if not config.ALLOW_FULL_PHONE_ACCESS:
        candidate = (workspace_root / cleaned).resolve()
        if not candidate.is_relative_to(workspace_root):
            raise PermissionError(
                f"Safe mode active hai — sirf `{workspace_root}` allowed hai. "
                "Full phone access ke liye `/access` chalao."
            )
        return candidate

    expanded = Path(os.path.expanduser(cleaned))
    candidate = expanded.resolve() if expanded.is_absolute() else (workspace_root / expanded).resolve()

    if for_write and any(str(candidate).startswith(p) for p in BLOCKED_SYSTEM_PREFIXES):
        raise PermissionError(f"System path par write blocked hai: {candidate}")

    return candidate


def _ask_confirmation(prompt_text: str) -> bool:
    if not sys.stdin.isatty():
        return False
    UI.end_process_block()
    try:
        return input(prompt_text).strip().lower() == "y"
    except (EOFError, KeyboardInterrupt):
        return False


def read_file(path: str) -> str:
    UI.log_tool("📖", "READ", path)
    try:
        target = _resolve_path(path, for_write=False)
        if not target.is_file():
            return f"ERROR: File nahi mili: {target}"
        with target.open("r", encoding="utf-8", errors="replace") as f:
            chunk = f.read(MAX_READ_CHARS + 1)
        if not chunk:
            return "(File khali hai)"
        if len(chunk) > MAX_READ_CHARS:
            return chunk[:MAX_READ_CHARS] + f"\n... [truncated at {MAX_READ_CHARS} chars]"
        return chunk
    except Exception as err:
        return f"ERROR: {err}"


def write_file(path: str, content: str) -> str:
    text = str(content)
    UI.log_tool("✍️", "WRITE", f"{path} ({len(text)} chars)")
    try:
        target = _resolve_path(path, for_write=True)
        if target.exists() and target.is_dir():
            return f"ERROR: '{target}' ek folder hai, file ka naam do."
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return f"SUCCESS: File likh di gayi -> {target} ({len(text)} chars)"
    except Exception as err:
        return f"ERROR: {err}"


def edit_file(path: str, old_text: str, new_text: str) -> str:
    UI.log_tool("🔧", "EDIT", path)
    if not old_text:
        return "ERROR: 'old_text' khali nahi ho sakta."
    try:
        target = _resolve_path(path, for_write=True)
        if not target.is_file():
            return f"ERROR: File nahi mili: {target}"
        content = target.read_text(encoding="utf-8", errors="replace")
        if old_text not in content:
            return f"ERROR: Exact 'old_text' snippet '{target}' me nahi mila."
        updated = content.replace(old_text, str(new_text), 1)
        target.write_text(updated, encoding="utf-8")
        return f"SUCCESS: File update ho gayi -> {target}"
    except Exception as err:
        return f"ERROR: {err}"


def list_dir(path: str = ".") -> str:
    UI.log_tool("📂", "LS", path)
    try:
        target = _resolve_path(path, for_write=False)
        if not target.is_dir():
            return f"ERROR: Directory nahi mili: {target}"
        entries = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        if not entries:
            return f"(Folder khali hai: {target})"
        lines = [f"📂 {target}"]
        for entry in entries[:120]:
            tag = "[DIR] " if entry.is_dir() else "[FILE]"
            lines.append(f"  {tag} {entry.name}")
        return "\n".join(lines)
    except Exception as err:
        return f"ERROR: {err}"


def search_files(query: str, path: str = ".", content_search: bool = False) -> str:
    UI.log_tool("🔎", "FIND", f"'{query}' in {path}")
    q = (query or "").strip().lower()
    if not q:
        return "ERROR: Search query khali hai."
    try:
        root = _resolve_path(path, for_write=False)
        if not root.is_dir():
            return f"ERROR: Directory nahi mili: {root}"

        skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "venv"}
        matches: list[str] = []

        for current_root, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in skip_dirs]
            for fname in files:
                full = Path(current_root) / fname
                if not content_search:
                    if q in fname.lower():
                        matches.append(str(full))
                else:
                    try:
                        if full.stat().st_size > 200_000:
                            continue
                        text = full.read_text(encoding="utf-8", errors="ignore")
                        if q in text.lower():
                            matches.append(str(full))
                    except OSError:
                        continue
                if len(matches) >= 40:
                    break
            if len(matches) >= 40:
                break

        if not matches:
            return f"Koi match nahi mila for '{query}' inside {root}"
        return "\n".join(matches)
    except Exception as err:
        return f"ERROR: {err}"


def run_python(code: str) -> str:
    preview = (code or "").strip().splitlines()[0][:70] if code else ""
    UI.log_tool("🐍", "PYTHON", preview)
    if not (code or "").strip():
        return "ERROR: Run karne ke liye Python code khali hai."
    try:
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(config.WORKSPACE_DIR),
            capture_output=True,
            text=True,
            timeout=config.PYTHON_EXEC_TIMEOUT_SECONDS,
        )
        color = UI.GREEN if proc.returncode == 0 else UI.RED
        UI.log("DONE", f"python exit={proc.returncode}", color)

        result = f"EXIT_CODE: {proc.returncode}"
        if proc.stdout.strip():
            result += f"\nSTDOUT:\n{proc.stdout.strip()}"
        if proc.stderr.strip():
            result += f"\nSTDERR:\n{proc.stderr.strip()}"
        return result[:3500]
    except subprocess.TimeoutExpired:
        return f"ERROR: Python code {config.PYTHON_EXEC_TIMEOUT_SECONDS}s timeout exceed kar gaya."
    except Exception as err:
        return f"ERROR: Python run fail hua: {err}"


def run_shell(command: str, cwd: str = "") -> str:
    cmd = (command or "").strip()
    if not cmd:
        return "ERROR: Empty shell command."

    UI.log_tool("💻", "CMD", cmd)

    if any(re.search(pat, cmd) for pat in DANGEROUS_SHELL_PATTERNS):
        if not _ask_confirmation(f"\n⚠️ [SAFETY] Destructive command detected: `{cmd}`\nRun karun? (y/N): "):
            UI.log("CANCEL", "Owner ne risky command reject kiya", UI.YELLOW)
            return "CANCELLED: Owner ne destructive command reject kar diya."

    try:
        run_dir = _resolve_path(cwd, for_write=False) if cwd else config.WORKSPACE_DIR
        if not run_dir.is_dir():
            run_dir = config.WORKSPACE_DIR
    except Exception:
        run_dir = config.WORKSPACE_DIR

    t0 = time.time()
    try:
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=str(run_dir),
            capture_output=True,
            text=True,
            timeout=config.SHELL_EXEC_TIMEOUT_SECONDS,
        )
        dt = time.time() - t0
        color = UI.GREEN if proc.returncode == 0 else UI.RED
        UI.log("DONE", f"shell exit={proc.returncode} ({dt:.1f}s)", color)

        combined = f"EXIT_CODE: {proc.returncode}"
        if proc.stdout.strip():
            combined += f"\nSTDOUT:\n{proc.stdout.strip()}"
        if proc.stderr.strip():
            combined += f"\nSTDERR:\n{proc.stderr.strip()}"
        return combined[:4000]
    except subprocess.TimeoutExpired:
        UI.log("TIMEOUT", f"Command >{config.SHELL_EXEC_TIMEOUT_SECONDS}s", UI.RED)
        return (
            f"ERROR: Command timed out after {config.SHELL_EXEC_TIMEOUT_SECONDS}s. "
            "Agar yeh web server hai toh `start_server` tool use karo!"
        )
    except Exception as err:
        return f"ERROR: Shell error: {err}"


def _find_free_port(preferred: int = 8080) -> int:
    for port in range(preferred, preferred + 40):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return preferred


def _load_servers() -> list[dict[str, Any]]:
    if not config.SERVERS_FILE.exists():
        return []
    try:
        data = json.loads(config.SERVERS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save_servers(servers: list[dict[str, Any]]) -> None:
    try:
        config.SERVERS_FILE.write_text(json.dumps(servers, indent=2), encoding="utf-8")
    except OSError:
        pass


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def start_server(command: str = "", directory: str = ".", port: int = 8080) -> str:
    try:
        target_dir = _resolve_path(directory, for_write=False)
        if not target_dir.is_dir():
            return f"ERROR: Folder nahi mila: {target_dir}"

        chosen_port = _find_free_port(int(port or 8080))
        final_cmd = (
            command.replace("{port}", str(chosen_port)).strip()
            if (command or "").strip()
            else f"{sys.executable} -m http.server {chosen_port} --bind 127.0.0.1"
        )

        UI.log_tool("🚀", "SERVER", f"{final_cmd} (dir={target_dir.name})")

        log_path = config.LOGS_DIR / f"server_{chosen_port}.log"
        log_file = log_path.open("w", encoding="utf-8")
        proc = subprocess.Popen(
            final_cmd,
            shell=True,
            cwd=str(target_dir),
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        log_file.close()

        time.sleep(1.2)
        if proc.poll() is not None:
            err_out = log_path.read_text(encoding="utf-8", errors="replace")[:800]
            return f"ERROR: Server turant band ho gaya (exit={proc.returncode}). Log:\n{err_out}"

        servers = [s for s in _load_servers() if _pid_alive(int(s.get("pid", -1)))]
        servers.append(
            {
                "pid": proc.pid,
                "port": chosen_port,
                "url": f"http://127.0.0.1:{chosen_port}",
                "command": final_cmd,
                "dir": str(target_dir),
                "log": str(log_path),
            }
        )
        _save_servers(servers)

        return (
            f"SUCCESS: Server live hai!\n"
            f"URL: http://127.0.0.1:{chosen_port}\n"
            f"PID: {proc.pid}\n"
            f"Folder: {target_dir}\n"
            f"Stop karne ke liye: `stop_server` tool ya CLI me `/servers`"
        )
    except Exception as err:
        return f"ERROR: Server start nahi ho paya: {err}"


def stop_server(pid: int = 0) -> str:
    UI.log_tool("🛑", "STOPSRV", f"pid={pid or 'ALL'}")
    servers = _load_servers()
    remaining: list[dict[str, Any]] = []
    stopped = 0

    for srv in servers:
        srv_pid = int(srv.get("pid", -1))
        if pid == 0 or srv_pid == pid:
            try:
                os.killpg(os.getpgid(srv_pid), signal.SIGTERM)
                stopped += 1
            except OSError:
                try:
                    os.kill(srv_pid, signal.SIGTERM)
                    stopped += 1
                except OSError:
                    pass
        elif _pid_alive(srv_pid):
            remaining.append(srv)

    _save_servers(remaining)
    return f"SUCCESS: {stopped} background server(s) stop kar diye gaye."


def list_active_servers() -> str:
    servers = [s for s in _load_servers() if _pid_alive(int(s.get("pid", -1)))]
    _save_servers(servers)
    if not servers:
        return "🌐 Abhi koi background server running nahi hai."
    lines = ["🌐 Running Kaiser Background Servers:"]
    for s in servers:
        lines.append(f"  • {s['url']}  (PID: {s['pid']} | Dir: {s['dir']})")
    return "\n".join(lines)


def web_search(query: str) -> str:
    q = (query or "").strip()
    UI.log_tool("🌐", "SEARCH", q)
    if not q:
        return "ERROR: Search query khali hai."
    try:
        resp = requests.get(
            "https://api.duckduckgo.com/",
            params={"q": q, "format": "json", "no_html": 1, "skip_disambig": 1},
            timeout=10,
            headers={"User-Agent": "KaiserAI-Termux/2.1"},
        )
        resp.raise_for_status()
        data = resp.json()

        snippets: list[str] = []
        if data.get("AbstractText"):
            snippets.append(f"Summary: {data['AbstractText']}")
        for topic in data.get("RelatedTopics", [])[:5]:
            if isinstance(topic, dict) and topic.get("Text"):
                snippets.append(f"- {topic['Text']}")

        if snippets:
            return "\n".join(snippets)[:3000]
        return f"[web_search] '{q}' ke liye direct instant summary nahi mili."
    except Exception as err:
        return f"[web_search] Search unavailable ({err})."


def web_fetch(url: str) -> str:
    target_url = (url or "").strip()
    UI.log_tool("🌍", "FETCH", target_url)
    if not target_url.startswith(("http://", "https://")):
        return "ERROR: URL http:// ya https:// se start hona chahiye."
    try:
        resp = requests.get(
            target_url,
            timeout=12,
            headers={"User-Agent": "KaiserAI-Termux/2.1"},
        )
        resp.raise_for_status()
        raw = resp.text
        cleaned = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.DOTALL | re.IGNORECASE)
        cleaned = re.sub(r"<[^>]+>", " ", cleaned)
        cleaned = html.unescape(re.sub(r"\s+", " ", cleaned)).strip()
        return cleaned[:5000] or "(Page me readable text nahi mila)"
    except Exception as err:
        return f"ERROR: Webpage fetch fail hua: {err}"


def _has_adb_device() -> bool:
    try:
        res = subprocess.run(["adb", "devices"], capture_output=True, text=True, timeout=5)
        lines = [line.strip() for line in res.stdout.splitlines()[1:] if line.strip()]
        return any(line.endswith("\tdevice") or " device" in line for line in lines)
    except Exception:
        return False


def manage_apps(action: str, target: str = "") -> str:
    act = (action or "").strip().lower()
    tgt = (target or "").strip()
    UI.log_tool("📱", "APP", f"{act} {tgt}".strip())

    try:
        if act == "list":
            cmd = ["adb", "shell", "pm", "list", "packages", "-3"] if _has_adb_device() else ["pm", "list", "packages", "-3"]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            if proc.returncode != 0 or not proc.stdout.strip():
                return (
                    "INFO: Android ne direct app list block kar rakhi hai. "
                    "Full app control ke liye Termux me Wireless ADB connect karo (README dekho)."
                )
            pkgs = [line.replace("package:", "").strip() for line in proc.stdout.splitlines()]
            if tgt:
                pkgs = [p for p in pkgs if tgt.lower() in p.lower()]
            return "\n".join(pkgs[:50]) or "Koi matching app nahi mila."

        if act == "open_app":
            if not tgt:
                return "ERROR: Package name do (e.g., com.whatsapp)."
            if not re.fullmatch(r"[A-Za-z0-9._-]+", tgt):
                return f"ERROR: Invalid Android package name: {tgt}"
            if _has_adb_device():
                cmd = ["adb", "shell", "monkey", "-p", tgt, "-c", "android.intent.category.LAUNCHER", "1"]
            else:
                cmd = [
                    "am", "start", "--user", "0",
                    "-a", "android.intent.action.MAIN",
                    "-c", "android.intent.category.LAUNCHER",
                    "-p", tgt,
                ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            if proc.returncode == 0:
                return f"SUCCESS: App launch command bhej diya -> {tgt}"
            return f"INFO: Launch restricted ({proc.stderr.strip()[:200]}). Wireless ADB connect karke try karo."

        if act == "open_file":
            if tgt.startswith(("http://", "https://")):
                proc = subprocess.run(["termux-open-url", tgt], capture_output=True, text=True, timeout=10)
                return f"SUCCESS: Browser me URL open kar diya -> {tgt}" if proc.returncode == 0 else f"ERROR: {proc.stderr.strip()}"
            file_path = _resolve_path(tgt, for_write=False)
            if not file_path.exists():
                return f"ERROR: File nahi mili: {file_path}"
            proc = subprocess.run(["termux-open", str(file_path)], capture_output=True, text=True, timeout=10)
            return f"SUCCESS: File open kar di gayi -> {file_path}" if proc.returncode == 0 else f"ERROR: {proc.stderr.strip()}"

        return "ERROR: Invalid action. Use 'list', 'open_app', ya 'open_file'."
    except FileNotFoundError as err:
        return f"INFO: Required Termux tool missing ({err}). Run: `pkg install termux-api android-tools`"
    except Exception as err:
        return f"ERROR: App tool fail hua: {err}"


def termux_device(action: str, text: str = "", title: str = "Kaiser AI") -> str:
    act = (action or "").strip().lower()
    UI.log_tool("🔋", "DEVICE", act)
    try:
        if act == "battery":
            proc = subprocess.run(["termux-battery-status"], capture_output=True, text=True, timeout=8)
            return proc.stdout.strip() or proc.stderr.strip() or "No battery info"
        if act == "notify":
            proc = subprocess.run(
                ["termux-notification", "--title", title or "Kaiser AI", "--content", text or "Task complete!"],
                capture_output=True,
                text=True,
                timeout=8,
            )
            return "SUCCESS: Notification bhej diya!" if proc.returncode == 0 else f"ERROR: {proc.stderr.strip()}"
        if act == "clipboard_get":
            proc = subprocess.run(["termux-clipboard-get"], capture_output=True, text=True, timeout=8)
            return proc.stdout.strip()[:2000] or "(Clipboard khali hai)"
        if act == "clipboard_set":
            proc = subprocess.run(["termux-clipboard-set", text], capture_output=True, text=True, timeout=8)
            return "SUCCESS: Clipboard update ho gaya!" if proc.returncode == 0 else f"ERROR: {proc.stderr.strip()}"
        if act == "tts":
            proc = subprocess.run(["termux-tts-speak", text], capture_output=True, text=True, timeout=15)
            return "SUCCESS: TTS complete!" if proc.returncode == 0 else f"ERROR: {proc.stderr.strip()}"
        return "ERROR: Invalid action. Use battery, notify, clipboard_get, clipboard_set, ya tts."
    except FileNotFoundError:
        return "INFO: Termux:API install nahi hai (`pkg install termux-api` + F-Droid Termux:API app)."
    except Exception as err:
        return f"ERROR: Device tool failed: {err}"


def save_memory(note: str, section: str = "rules") -> str:
    UI.log_tool("🧠", "MEMORY", f"[{section}] {note}")
    if _MEMORY_REF is None:
        return "ERROR: Memory manager initialized nahi hai."
    saved = _MEMORY_REF.add_rule(note, section=section)
    return (
        f"SUCCESS: Permanently saved to kaiser_memory.md under '{section}'."
        if saved
        else "INFO: Rule pehle se memory me saved hai ya too short tha."
    )


TOOL_FUNCTIONS: dict[str, Callable[..., str]] = {
    "read_file": read_file,
    "write_file": write_file,
    "edit_file": edit_file,
    "list_dir": list_dir,
    "search_files": search_files,
    "run_python": run_python,
    "run_shell": run_shell,
    "start_server": start_server,
    "stop_server": stop_server,
    "web_search": web_search,
    "web_fetch": web_fetch,
    "manage_apps": manage_apps,
    "termux_device": termux_device,
    "save_memory": save_memory,
}

OPENAI_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a text file from workspace or phone storage.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "File path."}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a file with full text content.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative (inside workspace) or absolute file path."},
                    "content": {"type": "string", "description": "Full content to write."},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Replace an exact snippet inside an existing file without rewriting the whole file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path."},
                    "old_text": {"type": "string", "description": "Exact existing text to replace."},
                    "new_text": {"type": "string", "description": "Replacement text."},
                },
                "required": ["path", "old_text", "new_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List files and folders inside a directory.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Directory path (default '.')."}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "Find files by filename or search text inside files.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Filename or text snippet to search."},
                    "path": {"type": "string", "description": "Root directory (default '.')."},
                    "content_search": {"type": "boolean", "description": "True to search inside file contents."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_python",
            "description": "Execute Python code in a subprocess with a 10-second timeout.",
            "parameters": {
                "type": "object",
                "properties": {"code": {"type": "string", "description": "Python code to run."}},
                "required": ["code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_shell",
            "description": "Autonomously run a Termux shell command (pip, git, npm, python, ls, curl, etc.).",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Shell command to execute."},
                    "cwd": {"type": "string", "description": "Optional working directory."},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "start_server",
            "description": "Start a background web/API server for a built website/app and return the live http://127.0.0.1:<port> URL.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Optional server command (empty for static Python HTTP server)."},
                    "directory": {"type": "string", "description": "Project folder to serve."},
                    "port": {"type": "integer", "description": "Preferred port (default 8080)."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "stop_server",
            "description": "Stop a running background server by PID (or 0 to stop all).",
            "parameters": {
                "type": "object",
                "properties": {"pid": {"type": "integer", "description": "Process ID (0 for all)."}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Search the web for factual info or docs.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Search query."}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_fetch",
            "description": "Fetch and read clean text content from a webpage URL.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string", "description": "Full http/https URL."}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_apps",
            "description": "List Android apps, open an app by package name, or open a file/URL on the phone.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "open_app", "open_file"]},
                    "target": {"type": "string", "description": "Optional filter, package name, file path, or URL."},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "termux_device",
            "description": "Interact with Android device via Termux:API (battery, notify, clipboard_get, clipboard_set, tts).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["battery", "notify", "clipboard_get", "clipboard_set", "tts"]},
                    "text": {"type": "string", "description": "Text for notify, clipboard_set, or tts."},
                    "title": {"type": "string", "description": "Title for notification."},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_memory",
            "description": "Permanently save a new learned rule, user preference, or completed project milestone into kaiser_memory.md.",
            "parameters": {
                "type": "object",
                "properties": {
                    "note": {"type": "string", "description": "Short 1-line reusable rule or milestone."},
                    "section": {"type": "string", "enum": ["rules", "preferences", "projects"]},
                },
                "required": ["note"],
            },
        },
    },
]


def execute_tool(name: str, arguments: dict[str, Any]) -> str:
    fn = TOOL_FUNCTIONS.get(name)
    if not fn:
        return f"ERROR: Unknown tool '{name}'. Available: {', '.join(TOOL_FUNCTIONS.keys())}"
    if not isinstance(arguments, dict):
        arguments = {}
    try:
        return str(fn(**arguments))
    except TypeError as err:
        return f"ERROR: Tool '{name}' ke arguments galat hain: {err}"
    except Exception as err:
        return f"ERROR: Tool '{name}' crash hone se bacha liya gaya: {err}"


def format_tools_for_prompt() -> str:
    lines: list[str] = []
    for schema in OPENAI_TOOL_SCHEMAS:
        fn = schema["function"]
        params = list(fn["parameters"].get("properties", {}).keys())
        lines.append(f"- {fn['name']}({', '.join(params)}): {fn['description']}")
    return "\n".join(lines)
