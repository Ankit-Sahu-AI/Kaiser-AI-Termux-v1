"""
config.py — Kaiser AI Master Orchestrator ka central control panel.
Saare free-tier providers, multi-model pools (heavy + light), paths, aur runtime settings yahin hain.
Model IDs kahin aur hardcode nahi kiye gaye.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

BASE_DIR: Path = Path(__file__).resolve().parent
ENV_FILE: Path = BASE_DIR / ".env"

load_dotenv(ENV_FILE)

WORKSPACE_DIR: Path = BASE_DIR / "workspace"
LOGS_DIR: Path = BASE_DIR / "logs"

CACHE_FILE: Path = BASE_DIR / "cache.json"
USAGE_FILE: Path = BASE_DIR / "usage.json"
SESSION_FILE: Path = BASE_DIR / "session.json"
MEMORY_FILE: Path = BASE_DIR / "kaiser_memory.md"
DISCOVERED_MODELS_FILE: Path = BASE_DIR / "discovered_models.json"
RUN_LOG_FILE: Path = LOGS_DIR / "kaiser_run.log"
SERVERS_FILE: Path = LOGS_DIR / "servers.json"

LEGACY_MEMORY_PATHS: list[Path] = [
    Path("/storage/emulated/0/prsnl_termux/kaiser_memory.md"),
    Path.home() / "storage" / "shared" / "prsnl_termux" / "kaiser_memory.md",
]

for _folder in (WORKSPACE_DIR, LOGS_DIR):
    _folder.mkdir(parents=True, exist_ok=True)


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
        return value if value > 0 else default
    except ValueError:
        return default


# =============================================================================
# ACCESS & ORCHESTRATOR RUNTIME SETTINGS
# =============================================================================
ALLOW_FULL_PHONE_ACCESS: bool = (
    os.getenv("ALLOW_FULL_PHONE_ACCESS", "true").strip().lower() == "true"
)

NORMAL_MAX_STEPS: int = _env_int("MAX_AGENT_STEPS", 15)
MARATHON_MAX_STEPS: int = 45
MAX_SESSION_MESSAGES: int = 24

COOLDOWN_SECONDS: int = _env_int("COOLDOWN_SECONDS", 120)
RETRY_429_WAIT_SECONDS: int = 2
REQUEST_TIMEOUT_SECONDS: int = 40
PYTHON_EXEC_TIMEOUT_SECONDS: int = 10
SHELL_EXEC_TIMEOUT_SECONDS: int = 45

# =============================================================================
# FREE-TIER PROVIDERS & MULTI-MODEL POOLS (Priority Order)
# Har provider me multiple heavy + light models hain.
# Heavy fail hone par Kaiser automatically NEXT model -> LIGHT models -> NEXT provider switch karta hai!
# Plus: 404 aane par Kaiser live `/models` endpoint se active free models auto-discover kar leta hai.
# =============================================================================
PROVIDERS: list[dict[str, Any]] = [
    {
        "name": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "native_base_url": "https://generativelanguage.googleapis.com/v1beta",
        "env_key": "GEMINI_API_KEY",
        "models": {
            "heavy": [
                "gemini-3-flash-preview",
                "gemini-2.5-flash",
                "gemini-flash-latest",
                "gemma-4-31b-it",
            ],
            "light": [
                "gemini-3.1-flash-lite",
                "gemini-flash-lite-latest",
                "gemini-2.5-flash-lite",
                "gemma-4-26b-a4b-it",
            ],
        },
        "extra_headers": {},
    },
    {
        "name": "groq",
        "base_url": "https://api.groq.com/openai/v1",
        "env_key": "GROQ_API_KEY",
        "models": {
            "heavy": [
                "openai/gpt-oss-120b",
                "qwen/qwen3-32b",
                "llama-3.3-70b-versatile",
            ],
            "light": [
                "openai/gpt-oss-20b",
                "llama-3.1-8b-instant",
            ],
        },
        "extra_headers": {},
    },
    {
        "name": "nvidia",
        "base_url": "https://integrate.api.nvidia.com/v1",
        "env_key": "NVIDIA_API_KEY",
        # Live chat models automatically `/discover` ya first-use par fetch ho jayenge
        "models": {
            "heavy": [],
            "light": [],
        },
        "extra_headers": {},
    },
    {
        "name": "openrouter",
        "base_url": "https://openrouter.ai/api/v1",
        "env_key": "OPENROUTER_API_KEY",
        # OpenRouter me sirf free router ya ":free" suffix wale models hi use honge
        "models": {
            "heavy": [
                "openrouter/free",
                "deepseek/deepseek-r1:free",
                "qwen/qwen3-235b-a22b:free",
            ],
            "light": [
                "openrouter/free",
                "google/gemma-3-12b-it:free",
                "meta-llama/llama-3.2-3b-instruct:free",
            ],
        },
        "extra_headers": {
            "HTTP-Referer": "https://github.com/AnkitSahuAI",
            "X-Title": "Kaiser AI Termux Orchestrator",
        },
    },
]

_PLACEHOLDER_MARKERS: tuple[str, ...] = (
    "your_",
    "_here",
    "paste_key",
    "changeme",
)


def load_discovered_overrides() -> None:
    """Agar `/discover` ya auto-heal ne live free models save kiye hain toh unhe priority top par lagata hai."""
    if not DISCOVERED_MODELS_FILE.exists():
        return
    try:
        saved = json.loads(DISCOVERED_MODELS_FILE.read_text(encoding="utf-8"))
        if not isinstance(saved, dict):
            return
    except (OSError, json.JSONDecodeError):
        return

    for prov in PROVIDERS:
        p_saved = saved.get(prov["name"])
        if not isinstance(p_saved, dict):
            continue
        for tier in ("heavy", "light"):
            extra = p_saved.get(tier)
            if isinstance(extra, list) and extra:
                merged = list(dict.fromkeys([str(m) for m in extra] + prov["models"][tier]))
                prov["models"][tier] = merged


def save_discovered_overrides(provider_name: str, heavy: list[str], light: list[str]) -> None:
    """Auto-discovered clean live models ko save karta hai aur stale garbage list replace karta hai."""
    data: dict[str, Any] = {}
    if DISCOVERED_MODELS_FILE.exists():
        try:
            raw = json.loads(DISCOVERED_MODELS_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = raw
        except (OSError, json.JSONDecodeError):
            data = {}

    clean_heavy = list(dict.fromkeys(str(m) for m in heavy if m))[:8]
    clean_light = list(dict.fromkeys(str(m) for m in light if m))[:8]
    data[provider_name] = {"heavy": clean_heavy, "light": clean_light}
    try:
        DISCOVERED_MODELS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass

    for prov in PROVIDERS:
        if prov["name"] == provider_name:
            if clean_heavy:
                prov["models"]["heavy"] = list(clean_heavy)
            if clean_light:
                prov["models"]["light"] = list(clean_light)

load_discovered_overrides()


def reload_env() -> None:
    load_dotenv(ENV_FILE, override=True)


def get_valid_api_key(env_key: str) -> str:
    val = os.getenv(env_key, "").strip()
    if not val:
        return ""
    lower_val = val.lower()
    if any(marker in lower_val for marker in _PLACEHOLDER_MARKERS):
        return ""
    return val


def get_configured_provider_names() -> list[str]:
    return [p["name"] for p in PROVIDERS if get_valid_api_key(p["env_key"])]


def get_all_loaded_secrets() -> list[str]:
    secrets: list[str] = []
    for provider in PROVIDERS:
        val = get_valid_api_key(provider["env_key"])
        if val:
            secrets.append(val)
    return secrets


def mask_secrets(text: str) -> str:
    safe_text = str(text)
    for secret in get_all_loaded_secrets():
        safe_text = safe_text.replace(secret, "***REDACTED_KEY***")
    return safe_text


def update_env_values(updates: dict[str, str]) -> None:
    existing_lines: list[str] = []
    if ENV_FILE.exists():
        try:
            existing_lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
        except OSError:
            existing_lines = []

    updated_keys: set[str] = set()
    new_lines: list[str] = []

    for line in existing_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            new_lines.append(line)
            continue
        k = stripped.split("=", 1)[0].strip()
        if k in updates:
            new_lines.append(f"{k}={updates[k]}")
            updated_keys.add(k)
        else:
            new_lines.append(line)

    for k, v in updates.items():
        if k not in updated_keys:
            new_lines.append(f"{k}={v}")

    ENV_FILE.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    try:
        os.chmod(ENV_FILE, 0o600)
    except OSError:
        pass
    reload_env()
