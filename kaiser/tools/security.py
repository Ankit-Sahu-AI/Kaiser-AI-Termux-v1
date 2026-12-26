"""Security guards for paths, shell commands, URLs (SSRF + RFC1918), file locks, and static scanning."""

from __future__ import annotations

import ast
import ipaddress
import re
import socket
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from kaiser.config import KaiserConfig

BLOCKED_SYSTEM_PATHS: tuple[Path, ...] = (
    Path("/system"),
    Path("/proc"),
    Path("/dev"),
    Path("/etc"),
    Path("/root"),
    Path("/boot"),
    Path("/sys"),
)

# Commands that must NEVER execute autonomously.
_BLOCKED_SHELL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("fork_bomb", re.compile(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:")),
    ("raw_disk_wipe", re.compile(r"\bmkfs(\.[a-z0-9]+)?\b", re.IGNORECASE)),
    ("dd_raw_write", re.compile(r"\bdd\b.*\bof=/dev/", re.IGNORECASE)),
    ("redirect_block_dev", re.compile(r">\s*/dev/(sd[a-z]|mmcblk|nvme|loop)", re.IGNORECASE)),
    ("wipe_root", re.compile(r"\brm\b\s+.*(-[a-zA-Z]*r[a-zA-Z]*f|-[a-zA-Z]*f[a-zA-Z]*r|--recursive\s+--force|--force\s+--recursive).*\s+(/|\*$|/\*|\$HOME/?\*?|~/?\*?|/sdcard/?\*?|/storage/emulated/0/?\*?)(?:\s|;|$|&|\||\)|`)")),
    ("python_rmtree_root", re.compile(r"shutil\.rmtree\s*\(\s*['\"](/|~|/sdcard|/storage/emulated/0)['\"]", re.IGNORECASE)),
    ("power_control", re.compile(r"\b(shutdown|reboot|poweroff|halt)\b", re.IGNORECASE)),
)

# Commands requiring explicit user confirmation.
_DESTRUCTIVE_SHELL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("recursive_rm", re.compile(r"\brm\b\s+.*(-[a-zA-Z]*r|--recursive)", re.IGNORECASE)),
    ("curl_pipe_shell", re.compile(r"\b(curl|wget)\b.*\|\s*(sh|bash|zsh|python3?)\b", re.IGNORECASE)),
    ("chmod_777", re.compile(r"\bchmod\b.*(-R|--recursive).*777", re.IGNORECASE)),
    ("privilege_escalation", re.compile(r"(?:^|[;&|(`]\s*)(sudo|su)\b")),
    ("git_force_push", re.compile(r"\bgit\s+push\b.*(--force|-f)\b", re.IGNORECASE)),
    ("git_hard_reset", re.compile(r"\bgit\s+reset\s+--hard\b", re.IGNORECASE)),
    ("git_clean_force", re.compile(r"\bgit\s+clean\b.*-[a-zA-Z]*f", re.IGNORECASE)),
    ("kill_all", re.compile(r"\b(killall|pkill\s+-9)\b", re.IGNORECASE)),
    ("pkg_remove", re.compile(r"\b(pkg|apt|apt-get)\s+(remove|purge|uninstall)\b", re.IGNORECASE)),
    ("dd_command", re.compile(r"\bdd\b\s+if=", re.IGNORECASE)),
    ("shell_eval", re.compile(r"(?:^|[;&|]\s*)eval\s+", re.IGNORECASE)),
    ("overwrite_ssh_keys", re.compile(r">\s*~?/?\.?ssh/authorized_keys", re.IGNORECASE)),
)

_METADATA_HOSTS: frozenset[str] = frozenset(
    {"metadata.google.internal", "metadata.goog", "169.254.169.254", "100.100.100.200"}
)

_CODE_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z\-_]{25,}")),
    ("groq_api_key", re.compile(r"gsk_[0-9A-Za-z]{20,}")),
    ("nvidia_api_key", re.compile(r"nvapi-[0-9A-Za-z\-_]{20,}")),
    ("openrouter_key", re.compile(r"sk-or-v1-[0-9A-Za-z]{20,}")),
    ("anthropic_key", re.compile(r"sk-ant-[0-9A-Za-z\-_]{20,}")),
    ("openai_key", re.compile(r"sk-[0-9A-Za-z\-_]{24,}")),
    ("github_token", re.compile(r"(?:ghp_[0-9A-Za-z]{20,}|github_pat_[0-9A-Za-z_]{20,})")),
    ("aws_access_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)

_CRITICAL_FILENAMES: frozenset[str] = frozenset(
    {".env", "id_rsa", "id_ed25519", "authorized_keys", "mcp_servers.json", "config"}
)


class FileLockManager:
    """Per-path reentrant lock manager preventing concurrent write races across parallel agents."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, threading.RLock] = {}

    def lock_for(self, path: Path) -> threading.RLock:
        key = str(path.resolve())
        with self._guard:
            lock = self._locks.get(key)
            if lock is None:
                lock = threading.RLock()
                self._locks[key] = lock
            return lock


GLOBAL_FILE_LOCKS = FileLockManager()


def classify_shell_command(command: str) -> tuple[str, str]:
    """Classify a shell command into ('safe' | 'destructive' | 'blocked', reason)."""
    cmd = (command or "").strip()
    if not cmd:
        return "blocked", "Empty command"
    for label, pat in _BLOCKED_SHELL_PATTERNS:
        if pat.search(cmd):
            return "blocked", f"Blocked dangerous pattern: {label}"
    for label, pat in _DESTRUCTIVE_SHELL_PATTERNS:
        if pat.search(cmd):
            return "destructive", f"Potentially destructive operation: {label}"
    return "safe", ""


def resolve_safe_path(
    config: KaiserConfig,
    raw_path: str,
    for_write: bool = False,
) -> Path:
    """Resolve path with strict workspace confinement in safe mode & segment-safe system blocking."""
    cleaned = (raw_path or ".").strip()
    if "\x00" in cleaned:
        raise PermissionError("Null byte detected in path.")
    workspace_root = config.workspace_dir.resolve()

    if not config.allow_full_phone_access:
        candidate = (workspace_root / cleaned).resolve()
        if not candidate.is_relative_to(workspace_root):
            raise PermissionError(
                f"Safe Workspace Mode active — access restricted to `{workspace_root}`."
            )
    else:
        expanded = Path(cleaned).expanduser()
        candidate = expanded.resolve() if expanded.is_absolute() else (workspace_root / expanded).resolve()

    if for_write:
        for sys_path in BLOCKED_SYSTEM_PATHS:
            if candidate == sys_path or candidate.is_relative_to(sys_path):
                raise PermissionError(f"Write blocked to system path: {candidate}")

    return candidate


def is_critical_file(path: Path) -> bool:
    if path.name in _CRITICAL_FILENAMES:
        return True
    parts = set(path.parts)
    if ".git" in parts and (path.name == "config" or "hooks" in parts):
        return True
    if ".ssh" in parts:
        return True
    return False


def _is_blocked_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address, allow_loopback: bool) -> bool:
    if ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_reserved or ip_obj.is_unspecified:
        return True
    if ip_obj.is_loopback:
        return not allow_loopback
    if ip_obj.is_private and not allow_loopback:
        return True
    return False


def validate_url(url: str, allow_loopback: bool = False) -> tuple[bool, str]:
    """Validate URL scheme and block SSRF targets (cloud metadata, link-local, RFC1918 private IPs)."""
    target = (url or "").strip()
    try:
        parsed = urlparse(target)
    except Exception:
        return False, "Malformed URL"

    if parsed.scheme not in ("http", "https"):
        return False, "URL must start with http:// or https://"
    if parsed.username or parsed.password:
        return False, "Credentials in URL are not allowed"

    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "URL missing hostname"
    if host in _METADATA_HOSTS:
        return False, f"Blocked metadata host: {host}"

    try:
        ip = ipaddress.ip_address(host)
        if _is_blocked_ip(ip, allow_loopback=allow_loopback):
            return False, f"Blocked IP address range: {host}"
    except ValueError:
        if host == "localhost" and not allow_loopback:
            return False, "Blocked localhost URL"
        if not allow_loopback:
            try:
                resolved = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
                for entry in resolved:
                    addr = entry[4][0]
                    ip = ipaddress.ip_address(addr)
                    if addr in _METADATA_HOSTS or _is_blocked_ip(ip, allow_loopback=False):
                        return False, f"Host {host} resolves to blocked address {addr}"
            except (OSError, ValueError):
                pass

    return True, ""


def scan_text_for_security_issues(text: str, filename: str = "") -> list[dict[str, Any]]:
    """Static regex + Python AST scanner for hardcoded secrets and risky code patterns."""
    findings: list[dict[str, Any]] = []
    lines = text.splitlines()

    for line_no, line in enumerate(lines, start=1):
        for name, pat in _CODE_SECRET_PATTERNS:
            if pat.search(line):
                findings.append(
                    {
                        "severity": "HIGH",
                        "type": f"hardcoded_{name}",
                        "file": filename,
                        "line": line_no,
                        "detail": f"Potential {name} detected (value omitted)",
                    }
                )

    if filename.endswith(".py"):
        try:
            tree = ast.parse(text, filename=filename)
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    fn_name = ""
                    if isinstance(node.func, ast.Name):
                        fn_name = node.func.id
                    elif isinstance(node.func, ast.Attribute):
                        fn_name = node.func.attr

                    if fn_name in ("eval", "exec"):
                        findings.append(
                            {
                                "severity": "HIGH",
                                "type": f"unsafe_{fn_name}",
                                "file": filename,
                                "line": getattr(node, "lineno", 0),
                                "detail": f"Use of `{fn_name}()` can allow arbitrary code execution.",
                            }
                        )
                    elif fn_name in ("system", "popen"):
                        findings.append(
                            {
                                "severity": "MEDIUM",
                                "type": f"shell_{fn_name}",
                                "file": filename,
                                "line": getattr(node, "lineno", 0),
                                "detail": f"Use of `{fn_name}()` invokes a shell; prefer subprocess with list args.",
                            }
                        )
                    elif fn_name in ("run", "Popen", "call", "check_output"):
                        for kw in node.keywords:
                            if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                                findings.append(
                                    {
                                        "severity": "MEDIUM",
                                        "type": "subprocess_shell_true",
                                        "file": filename,
                                        "line": getattr(node, "lineno", 0),
                                        "detail": "subprocess call uses shell=True; validate inputs carefully.",
                                    }
                                )
                    elif fn_name in ("loads", "load") and isinstance(node.func, ast.Attribute):
                        if isinstance(node.func.value, ast.Name) and node.func.value.id == "pickle":
                            findings.append(
                                {
                                    "severity": "HIGH",
                                    "type": "unsafe_pickle",
                                    "file": filename,
                                    "line": getattr(node, "lineno", 0),
                                    "detail": "Untrusted pickle deserialization allows remote code execution.",
                                }
                            )
        except SyntaxError:
            pass

    return findings
