"""Execution & background server tools with scrubbed environments and risk gating."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
from typing import Any

from kaiser.config import KaiserConfig
from kaiser.tools.registry import ConfirmCallback, ToolRegistry, ToolSpec
from kaiser.tools.security import classify_shell_command, resolve_safe_path


def _find_free_port(preferred: int = 8080) -> int:
    for port in range(preferred, preferred + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return preferred


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _load_servers(config: KaiserConfig) -> list[dict[str, Any]]:
    if not config.servers_file.is_file():
        return []
    try:
        data = json.loads(config.servers_file.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save_servers(config: KaiserConfig, servers: list[dict[str, Any]]) -> None:
    try:
        config.servers_file.parent.mkdir(parents=True, exist_ok=True)
        config.servers_file.write_text(json.dumps(servers, indent=2), encoding="utf-8")
    except OSError:
        pass


def list_active_servers_text(config: KaiserConfig) -> str:
    servers = [s for s in _load_servers(config) if _pid_alive(int(s.get("pid", -1)))]
    _save_servers(config, servers)
    if not servers:
        return "🌐 No background servers are currently running."
    lines = ["🌐 Running Kaiser Background Servers:"]
    for s in servers:
        lines.append(f"  • {s['url']}  (PID: {s['pid']} | Dir: {s['dir']})")
    return "\n".join(lines)


def stop_servers_action(config: KaiserConfig, pid: int = 0) -> str:
    servers = _load_servers(config)
    remaining: list[dict[str, Any]] = []
    stopped = 0
    my_pid = os.getpid()
    my_pgid = os.getpgrp()

    for srv in servers:
        srv_pid = int(srv.get("pid", -1))
        if srv_pid <= 0 or srv_pid == my_pid:
            continue
        if pid == 0 or srv_pid == pid:
            try:
                pgid = os.getpgid(srv_pid)
                if pgid != my_pgid:
                    os.killpg(pgid, signal.SIGTERM)
                else:
                    os.kill(srv_pid, signal.SIGTERM)
                stopped += 1
            except OSError:
                try:
                    os.kill(srv_pid, signal.SIGTERM)
                    stopped += 1
                except OSError:
                    pass
        elif _pid_alive(srv_pid):
            remaining.append(srv)

    _save_servers(config, remaining)
    return f"SUCCESS: Stopped {stopped} background server(s)."


def register_exec_tools(
    registry: ToolRegistry,
    config: KaiserConfig,
    confirm: ConfirmCallback | None = None,
) -> None:
    def run_python(code: str) -> str:
        snippet = (code or "").strip()
        if not snippet:
            return "ERROR: Python code is empty."
        config.ensure_dirs()
        try:
            proc = subprocess.run(
                [sys.executable, "-c", snippet],
                cwd=str(config.workspace_dir),
                env=config.scrubbed_subprocess_env(),
                capture_output=True,
                text=True,
                timeout=config.python_exec_timeout_seconds,
            )
            result = f"EXIT_CODE: {proc.returncode}"
            if proc.stdout.strip():
                result += f"\nSTDOUT:\n{proc.stdout.strip()}"
            if proc.stderr.strip():
                result += f"\nSTDERR:\n{proc.stderr.strip()}"
            return config.mask_secrets(result)[:4000]
        except subprocess.TimeoutExpired:
            return f"ERROR: Python execution timed out after {config.python_exec_timeout_seconds}s."
        except Exception as err:
            return f"ERROR: Python execution failed: {err}"

    def run_shell(command: str, cwd: str = "") -> str:
        cmd = (command or "").strip()
        if not cmd:
            return "ERROR: Empty shell command."

        risk, reason = classify_shell_command(cmd)
        if risk == "blocked":
            return f"ERROR: Command blocked for safety ({reason})."
        if risk == "destructive" and config.confirm_destructive_tools:
            if confirm is None or not confirm(f"\n⚠️ [SAFETY] {reason}\nCommand: `{cmd}`\nRun it? (y/N): "):
                return f"CANCELLED: User rejected destructive command ({reason})."

        config.ensure_dirs()
        try:
            run_dir = resolve_safe_path(config, cwd, for_write=False) if cwd else config.workspace_dir
            if not run_dir.is_dir():
                run_dir = config.workspace_dir
        except Exception:
            run_dir = config.workspace_dir

        try:
            proc = subprocess.run(
                cmd,
                shell=True,
                cwd=str(run_dir),
                env=config.scrubbed_subprocess_env(),
                capture_output=True,
                text=True,
                timeout=config.shell_exec_timeout_seconds,
            )
            combined = f"EXIT_CODE: {proc.returncode}"
            if proc.stdout.strip():
                combined += f"\nSTDOUT:\n{proc.stdout.strip()}"
            if proc.stderr.strip():
                combined += f"\nSTDERR:\n{proc.stderr.strip()}"
            return config.mask_secrets(combined)[:4500]
        except subprocess.TimeoutExpired:
            return (
                f"ERROR: Command timed out after {config.shell_exec_timeout_seconds}s. "
                "For web servers, use `start_server` instead."
            )
        except Exception as err:
            return f"ERROR: Shell error: {err}"

    def start_server(command: str = "", directory: str = ".", port: int = 8080) -> str:
        config.ensure_dirs()
        try:
            target_dir = resolve_safe_path(config, directory, for_write=False)
            if not target_dir.is_dir():
                return f"ERROR: Directory not found: {target_dir}"

            chosen_port = _find_free_port(int(port or 8080))
            if (command or "").strip():
                final_cmd = command.replace("{port}", str(chosen_port)).strip()
                risk, reason = classify_shell_command(final_cmd)
                if risk == "blocked":
                    return f"ERROR: Server command blocked ({reason})."
                if risk == "destructive" and config.confirm_destructive_tools:
                    if confirm is None or not confirm(f"⚠️ [SAFETY] {reason}\nServer cmd: `{final_cmd}`\nRun? (y/N): "):
                        return f"CANCELLED: Server command rejected ({reason})."
            else:
                final_cmd = f"{sys.executable} -m http.server {chosen_port} --bind 127.0.0.1"

            log_path = config.logs_dir / f"server_{chosen_port}.log"
            with log_path.open("w", encoding="utf-8") as log_file:
                proc = subprocess.Popen(
                    final_cmd,
                    shell=True,
                    cwd=str(target_dir),
                    env=config.scrubbed_subprocess_env(),
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )

            time.sleep(1.0)
            if proc.poll() is not None:
                err_out = log_path.read_text(encoding="utf-8", errors="replace")[:800]
                return f"ERROR: Server exited immediately (code={proc.returncode}). Log:\n{err_out}"

            servers = [s for s in _load_servers(config) if _pid_alive(int(s.get("pid", -1)))]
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
            _save_servers(config, servers)
            return (
                f"SUCCESS: Server is live!\n"
                f"URL: http://127.0.0.1:{chosen_port}\n"
                f"PID: {proc.pid}\n"
                f"Folder: {target_dir}"
            )
        except Exception as err:
            return f"ERROR: Could not start server: {err}"

    def stop_server(pid: int = 0) -> str:
        return stop_servers_action(config, pid=int(pid or 0))

    def list_servers() -> str:
        return list_active_servers_text(config)

    registry.register(
        ToolSpec(
            name="run_python",
            description="Execute Python code in an isolated subprocess with scrubbed env and timeout.",
            handler=run_python,
            input_schema={
                "type": "object",
                "properties": {"code": {"type": "string", "description": "Python code to execute."}},
                "required": ["code"],
            },
            permission="exec",
            timeout_seconds=config.python_exec_timeout_seconds + 5,
            category="exec",
        )
    )
    registry.register(
        ToolSpec(
            name="run_shell",
            description="Run a validated Termux/Linux shell command with scrubbed environment.",
            handler=run_shell,
            input_schema={
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Shell command."},
                    "cwd": {"type": "string", "description": "Optional working directory."},
                },
                "required": ["command"],
            },
            permission="exec",
            timeout_seconds=config.shell_exec_timeout_seconds + 5,
            category="exec",
        )
    )
    registry.register(
        ToolSpec(
            name="start_server",
            description="Start a background local web server and return its http://127.0.0.1:<port> URL.",
            handler=start_server,
            input_schema={
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Optional server command."},
                    "directory": {"type": "string", "description": "Directory to serve."},
                    "port": {"type": "integer", "description": "Preferred port (default 8080)."},
                },
            },
            permission="exec",
            category="server",
        )
    )
    registry.register(
        ToolSpec(
            name="stop_server",
            description="Stop a managed background server by PID (or 0 to stop all).",
            handler=stop_server,
            input_schema={
                "type": "object",
                "properties": {"pid": {"type": "integer", "description": "PID to stop (0 for all)."}},
            },
            permission="exec",
            category="server",
        )
    )
    registry.register(
        ToolSpec(
            name="list_servers",
            description="List currently running background servers started by Kaiser.",
            handler=list_servers,
            input_schema={"type": "object", "properties": {}},
            permission="read",
            category="server",
        )
    )
