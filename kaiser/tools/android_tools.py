"""Android & Termux:API device integration tools with flag-injection guards and graceful fallbacks."""

from __future__ import annotations

import re
import subprocess

from kaiser.config import KaiserConfig
from kaiser.tools.registry import ToolRegistry, ToolSpec
from kaiser.tools.security import resolve_safe_path


def _has_adb_device() -> bool:
    try:
        res = subprocess.run(["adb", "devices"], capture_output=True, text=True, timeout=5)
        lines = [line.strip() for line in res.stdout.splitlines()[1:] if line.strip()]
        return any(line.endswith("\tdevice") or " device" in line for line in lines)
    except Exception:
        return False


def _sanitize_arg_value(val: str) -> str:
    """Prevent accidental CLI flag injection when values begin with '-'."""
    cleaned = str(val or "").strip()
    if cleaned.startswith("-"):
        return " " + cleaned
    return cleaned


def register_android_tools(registry: ToolRegistry, config: KaiserConfig) -> None:
    def manage_apps(action: str, target: str = "") -> str:
        act = (action or "").strip().lower()
        tgt = (target or "").strip()
        try:
            if act == "list":
                cmd = (
                    ["adb", "shell", "pm", "list", "packages", "-3"]
                    if _has_adb_device()
                    else ["pm", "list", "packages", "-3"]
                )
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
                if proc.returncode != 0 or not proc.stdout.strip():
                    return (
                        "INFO: Android blocked direct app listing. Connect Wireless ADB "
                        "in Termux for full app control."
                    )
                pkgs = [line.replace("package:", "").strip() for line in proc.stdout.splitlines()]
                if tgt:
                    pkgs = [p for p in pkgs if tgt.lower() in p.lower()]
                return "\n".join(pkgs[:60]) or "No matching apps found."

            if act == "open_app":
                if not tgt:
                    return "ERROR: Provide an Android package name (e.g. com.whatsapp)."
                if not re.fullmatch(r"[A-Za-z0-9._-]+", tgt):
                    return f"ERROR: Invalid Android package name: {tgt}"
                cmd = (
                    ["adb", "shell", "monkey", "-p", tgt, "-c", "android.intent.category.LAUNCHER", "1"]
                    if _has_adb_device()
                    else [
                        "am", "start", "--user", "0",
                        "-a", "android.intent.action.MAIN",
                        "-c", "android.intent.category.LAUNCHER",
                        "-p", tgt,
                    ]
                )
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
                if proc.returncode == 0:
                    return f"SUCCESS: Launch command sent for {tgt}"
                return f"INFO: Launch restricted ({proc.stderr.strip()[:180]})."

            if act == "open_file":
                if tgt.startswith(("http://", "https://")):
                    proc = subprocess.run(["termux-open-url", "--", tgt], capture_output=True, text=True, timeout=10)
                    return f"SUCCESS: Opened URL -> {tgt}" if proc.returncode == 0 else f"ERROR: {proc.stderr.strip()}"
                file_path = resolve_safe_path(config, tgt, for_write=False)
                if not file_path.exists():
                    return f"ERROR: File not found: {file_path}"
                proc = subprocess.run(["termux-open", str(file_path)], capture_output=True, text=True, timeout=10)
                return f"SUCCESS: Opened file -> {file_path}" if proc.returncode == 0 else f"ERROR: {proc.stderr.strip()}"

            return "ERROR: Invalid action. Use 'list', 'open_app', or 'open_file'."
        except FileNotFoundError as err:
            return f"INFO: Required Termux tool missing ({err}). Install via `pkg install termux-api android-tools`."
        except Exception as err:
            return f"ERROR: App tool failed: {err}"

    def termux_device(action: str, text: str = "", title: str = "Kaiser AI") -> str:
        act = (action or "").strip().lower()
        safe_text = _sanitize_arg_value(text)
        safe_title = _sanitize_arg_value(title or "Kaiser AI")
        try:
            if act == "battery":
                proc = subprocess.run(["termux-battery-status"], capture_output=True, text=True, timeout=8)
                return proc.stdout.strip() or proc.stderr.strip() or "No battery info available."
            if act == "notify":
                proc = subprocess.run(
                    ["termux-notification", "--title", safe_title, "--content", safe_text or "Task complete!"],
                    capture_output=True,
                    text=True,
                    timeout=8,
                )
                return "SUCCESS: Notification sent!" if proc.returncode == 0 else f"ERROR: {proc.stderr.strip()}"
            if act == "clipboard_get":
                proc = subprocess.run(["termux-clipboard-get"], capture_output=True, text=True, timeout=8)
                return proc.stdout.strip()[:2000] or "(Clipboard is empty)"
            if act == "clipboard_set":
                proc = subprocess.run(["termux-clipboard-set", safe_text], capture_output=True, text=True, timeout=8)
                return "SUCCESS: Clipboard updated!" if proc.returncode == 0 else f"ERROR: {proc.stderr.strip()}"
            if act == "tts":
                proc = subprocess.run(["termux-tts-speak", safe_text], capture_output=True, text=True, timeout=15)
                return "SUCCESS: TTS complete!" if proc.returncode == 0 else f"ERROR: {proc.stderr.strip()}"
            return "ERROR: Invalid action. Use battery, notify, clipboard_get, clipboard_set, or tts."
        except FileNotFoundError:
            return "INFO: Termux:API not available here. On Android install `pkg install termux-api` + Termux:API app."
        except Exception as err:
            return f"ERROR: Device tool failed: {err}"

    registry.register(
        ToolSpec(
            name="manage_apps",
            description="List Android apps, launch an app by package name, or open a file/URL on Termux.",
            handler=manage_apps,
            input_schema={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "open_app", "open_file"]},
                    "target": {"type": "string", "description": "Filter, package name, file path, or URL."},
                },
                "required": ["action"],
            },
            permission="device",
            category="android",
        )
    )
    registry.register(
        ToolSpec(
            name="termux_device",
            description="Interact with Android via Termux:API (battery, notify, clipboard_get, clipboard_set, tts).",
            handler=termux_device,
            input_schema={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["battery", "notify", "clipboard_get", "clipboard_set", "tts"]},
                    "text": {"type": "string", "description": "Text payload."},
                    "title": {"type": "string", "description": "Notification title."},
                },
                "required": ["action"],
            },
            permission="device",
            category="android",
        )
    )
