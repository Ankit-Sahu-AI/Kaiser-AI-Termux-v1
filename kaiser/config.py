"""Central configuration, zero-dependency .env loader, and secret redaction."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Optional python-dotenv support; pure-Python fallback works everywhere (incl. Termux).
try:
    from dotenv import load_dotenv as _dotenv_load
except ImportError:
    _dotenv_load = None

PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent
LEGACY_AGENT_DIR: Path = PROJECT_ROOT / "agent"

PLACEHOLDER_MARKERS: tuple[str, ...] = (
    "your_",
    "_here",
    "paste_key",
    "changeme",
    "example",
    "xxx",
)

# Regex patterns to catch API keys & tokens even if not currently loaded in env.
SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"AIza[0-9A-Za-z\-_]{25,}"),
    re.compile(r"gsk_[0-9A-Za-z]{20,}"),
    re.compile(r"nvapi-[0-9A-Za-z\-_]{20,}"),
    re.compile(r"sk-or-v1-[0-9A-Za-z]{20,}"),
    re.compile(r"sk-ant-[0-9A-Za-z\-_]{20,}"),
    re.compile(r"sk-[0-9A-Za-z\-_]{24,}"),
    re.compile(r"ghp_[0-9A-Za-z]{20,}"),
    re.compile(r"github_pat_[0-9A-Za-z_]{20,}"),
    re.compile(r"(?i)(api[_-]?key|secret|password|token)\s*[:=]\s*['\"]?([A-Za-z0-9_\-\.]{16,})['\"]?"),
)

LEGACY_MEMORY_PATHS: tuple[Path, ...] = (
    LEGACY_AGENT_DIR / "kaiser_memory.md",
    Path("/storage/emulated/0/prsnl_termux/kaiser_memory.md"),
    Path.home() / "storage" / "shared" / "prsnl_termux" / "kaiser_memory.md",
)


def parse_env_file(env_path: Path) -> dict[str, str]:
    """Parse a .env file without requiring python-dotenv."""
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    try:
        lines = env_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return values

    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if not key or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            continue
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        elif " #" in val:
            val = val.split(" #", 1)[0].strip()
        values[key] = val
    return values


def load_env_file(env_path: Path, override: bool = False) -> bool:
    """Load environment variables from env_path if it exists."""
    if not env_path.is_file():
        return False
    if _dotenv_load is not None:
        _dotenv_load(env_path, override=override)
        return True
    for k, v in parse_env_file(env_path).items():
        if override or k not in os.environ:
            os.environ[k] = v
    return True


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
        return val if val >= minimum else default
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return default


@dataclass
class ProviderSpec:
    """Configuration for a single LLM provider."""

    name: str
    base_url: str
    env_key: str
    protocol: str = "openai"  # "openai" | "anthropic" | "gemini_native"
    native_base_url: str = ""
    heavy_models: list[str] = field(default_factory=list)
    light_models: list[str] = field(default_factory=list)
    extra_headers: dict[str, str] = field(default_factory=dict)
    requires_key: bool = True
    is_free_tier: bool = True

    def models_for_tier(self, tier: str) -> list[str]:
        if tier == "light":
            return list(self.light_models)
        return list(self.heavy_models)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "base_url": self.base_url,
            "native_base_url": self.native_base_url,
            "env_key": self.env_key,
            "protocol": self.protocol,
            "models": {
                "heavy": list(self.heavy_models),
                "light": list(self.light_models),
            },
            "extra_headers": dict(self.extra_headers),
            "requires_key": self.requires_key,
            "is_free_tier": self.is_free_tier,
        }


def default_providers() -> list[ProviderSpec]:
    """Return default prioritized provider catalog (preserves v1 free-tier cascade)."""
    providers: list[ProviderSpec] = [
        ProviderSpec(
            name="gemini",
            base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            native_base_url="https://generativelanguage.googleapis.com/v1beta",
            env_key="GEMINI_API_KEY",
            protocol="openai",
            heavy_models=[
                "gemini-2.5-flash",
                "gemini-3-flash-preview",
                "gemini-flash-latest",
                "gemma-4-31b-it",
            ],
            light_models=[
                "gemini-2.5-flash-lite",
                "gemini-3.1-flash-lite",
                "gemini-flash-lite-latest",
                "gemma-4-26b-a4b-it",
            ],
            is_free_tier=True,
        ),
        ProviderSpec(
            name="groq",
            base_url="https://api.groq.com/openai/v1",
            env_key="GROQ_API_KEY",
            protocol="openai",
            heavy_models=[
                "llama-3.3-70b-versatile",
                "openai/gpt-oss-120b",
                "qwen/qwen3-32b",
            ],
            light_models=[
                "llama-3.1-8b-instant",
                "openai/gpt-oss-20b",
            ],
            is_free_tier=True,
        ),
        ProviderSpec(
            name="nvidia",
            base_url="https://integrate.api.nvidia.com/v1",
            env_key="NVIDIA_API_KEY",
            protocol="openai",
            heavy_models=[],
            light_models=[],
            is_free_tier=True,
        ),
        ProviderSpec(
            name="openrouter",
            base_url="https://openrouter.ai/api/v1",
            env_key="OPENROUTER_API_KEY",
            protocol="openai",
            heavy_models=[
                "openrouter/free",
                "deepseek/deepseek-r1:free",
                "qwen/qwen3-235b-a22b:free",
            ],
            light_models=[
                "openrouter/free",
                "google/gemma-3-12b-it:free",
                "meta-llama/llama-3.2-3b-instruct:free",
            ],
            extra_headers={
                "HTTP-Referer": "https://github.com/Ankit-Sahu-AI/Kaiser-AI-Termux-v1",
                "X-Title": "Kaiser AI Termux Multi-Agent Orchestrator",
            },
            is_free_tier=True,
        ),
        ProviderSpec(
            name="anthropic",
            base_url="https://api.anthropic.com/v1",
            env_key="ANTHROPIC_API_KEY",
            protocol="anthropic",
            heavy_models=[
                "claude-sonnet-4-20250514",
                "claude-3-5-sonnet-latest",
            ],
            light_models=[
                "claude-3-5-haiku-latest",
            ],
            is_free_tier=False,
        ),
        ProviderSpec(
            name="openai",
            base_url="https://api.openai.com/v1",
            env_key="OPENAI_API_KEY",
            protocol="openai",
            heavy_models=["gpt-4o", "gpt-4.1"],
            light_models=["gpt-4o-mini", "gpt-4.1-mini"],
            is_free_tier=False,
        ),
    ]

    custom_url = os.getenv("CUSTOM_LLM_BASE_URL", "").strip()
    custom_model = os.getenv("CUSTOM_LLM_MODEL", "").strip()
    if custom_url:
        providers.append(
            ProviderSpec(
                name="custom",
                base_url=custom_url.rstrip("/"),
                env_key="CUSTOM_LLM_API_KEY",
                protocol="openai",
                heavy_models=[custom_model] if custom_model else [],
                light_models=[custom_model] if custom_model else [],
                requires_key=False,
                is_free_tier=True,
            )
        )
    return providers


@dataclass
class KaiserConfig:
    """Runtime configuration container (no side effects on import)."""

    base_dir: Path = field(default_factory=lambda: LEGACY_AGENT_DIR)
    env_file: Path = field(default_factory=lambda: LEGACY_AGENT_DIR / ".env")
    workspace_dir: Path = field(default_factory=lambda: LEGACY_AGENT_DIR / "workspace")
    logs_dir: Path = field(default_factory=lambda: LEGACY_AGENT_DIR / "logs")
    data_dir: Path = field(default_factory=lambda: LEGACY_AGENT_DIR / "data")

    # Persistence files
    memory_file: Path = field(default_factory=lambda: LEGACY_AGENT_DIR / "kaiser_memory.md")
    db_file: Path = field(default_factory=lambda: LEGACY_AGENT_DIR / "data" / "kaiser.db")
    session_file: Path = field(default_factory=lambda: LEGACY_AGENT_DIR / "session.json")
    cache_file: Path = field(default_factory=lambda: LEGACY_AGENT_DIR / "cache.json")
    usage_file: Path = field(default_factory=lambda: LEGACY_AGENT_DIR / "usage.json")
    discovered_models_file: Path = field(
        default_factory=lambda: LEGACY_AGENT_DIR / "discovered_models.json"
    )
    run_log_file: Path = field(default_factory=lambda: LEGACY_AGENT_DIR / "logs" / "kaiser_run.log")
    servers_file: Path = field(default_factory=lambda: LEGACY_AGENT_DIR / "logs" / "servers.json")

    # Runtime settings
    allow_full_phone_access: bool = True
    confirm_destructive_tools: bool = True
    normal_max_steps: int = 15
    marathon_max_steps: int = 45
    max_session_messages: int = 30
    max_concurrent_agents: int = 3
    agent_timeout_seconds: int = 90
    tool_timeout_seconds: int = 30
    python_exec_timeout_seconds: int = 10
    shell_exec_timeout_seconds: int = 45
    request_timeout_seconds: int = 40
    cooldown_seconds: int = 120
    retry_429_wait_seconds: int = 2
    enable_streaming: bool = True
    enable_cache: bool = True
    cache_ttl_seconds: int = 1800
    max_cache_entries: int = 300
    context_max_chars: int = 24000

    # Persona / Localization
    user_name: str = "Ankit"
    device_name: str = "Android Termux"
    language: str = "hinglish"  # "hinglish" | "english" | "hindi"

    # Providers & per-agent overrides
    providers: list[ProviderSpec] = field(default_factory=default_providers)
    agent_model_overrides: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_env(cls, base_dir: Path | None = None, load_dotenv_files: bool = True) -> KaiserConfig:
        root = base_dir if base_dir is not None else LEGACY_AGENT_DIR
        root_env = PROJECT_ROOT / ".env"
        agent_env = root / ".env"

        if load_dotenv_files:
            if root_env.is_file():
                load_env_file(root_env, override=False)
            if agent_env.is_file():
                load_env_file(agent_env, override=False)

        env_file = root_env if root_env.is_file() else agent_env
        overrides: dict[str, str] = {}
        for k, v in os.environ.items():
            if k.startswith("KAISER_MODEL_") and v.strip():
                agent_name = k[len("KAISER_MODEL_") :].strip().lower()
                overrides[agent_name] = v.strip()

        cfg = cls(
            base_dir=root,
            env_file=env_file,
            workspace_dir=root / "workspace",
            logs_dir=root / "logs",
            data_dir=root / "data",
            memory_file=root / "kaiser_memory.md",
            db_file=root / "data" / "kaiser.db",
            session_file=root / "session.json",
            cache_file=root / "cache.json",
            usage_file=root / "usage.json",
            discovered_models_file=root / "discovered_models.json",
            run_log_file=root / "logs" / "kaiser_run.log",
            servers_file=root / "logs" / "servers.json",
            allow_full_phone_access=_env_bool("ALLOW_FULL_PHONE_ACCESS", True),
            confirm_destructive_tools=_env_bool("CONFIRM_DESTRUCTIVE_TOOLS", True),
            normal_max_steps=_env_int("MAX_AGENT_STEPS", 15),
            marathon_max_steps=_env_int("MARATHON_MAX_STEPS", 45),
            max_session_messages=_env_int("MAX_SESSION_MESSAGES", 30),
            max_concurrent_agents=_env_int("MAX_CONCURRENT_AGENTS", 3),
            agent_timeout_seconds=_env_int("AGENT_TIMEOUT_SECONDS", 90),
            tool_timeout_seconds=_env_int("TOOL_TIMEOUT_SECONDS", 30),
            python_exec_timeout_seconds=_env_int("PYTHON_EXEC_TIMEOUT_SECONDS", 10),
            shell_exec_timeout_seconds=_env_int("SHELL_EXEC_TIMEOUT_SECONDS", 45),
            request_timeout_seconds=_env_int("REQUEST_TIMEOUT_SECONDS", 40),
            cooldown_seconds=_env_int("COOLDOWN_SECONDS", 120),
            enable_streaming=_env_bool("ENABLE_STREAMING", True),
            enable_cache=_env_bool("ENABLE_CACHE", True),
            cache_ttl_seconds=_env_int("CACHE_TTL_SECONDS", 1800, minimum=0),
            context_max_chars=_env_int("CONTEXT_MAX_CHARS", 24000, minimum=2000),
            user_name=os.getenv("KAISER_USER_NAME", "Ankit").strip() or "Ankit",
            device_name=os.getenv("KAISER_DEVICE", "Android Termux").strip() or "Android Termux",
            language=os.getenv("KAISER_LANGUAGE", "hinglish").strip().lower() or "hinglish",
            providers=default_providers(),
            agent_model_overrides=overrides,
        )
        cfg.load_discovered_overrides()
        return cfg

    def ensure_dirs(self) -> None:
        """Create required runtime directories lazily."""
        for folder in (self.workspace_dir, self.logs_dir, self.data_dir):
            folder.mkdir(parents=True, exist_ok=True)

    def get_provider(self, name: str) -> ProviderSpec | None:
        low = name.lower()
        for p in self.providers:
            if p.name.lower() == low:
                return p
        return None

    def get_valid_api_key(self, env_key: str) -> str:
        if not env_key:
            return ""
        val = os.getenv(env_key, "").strip()
        if not val:
            return ""
        lower_val = val.lower()
        if any(marker in lower_val for marker in PLACEHOLDER_MARKERS):
            return ""
        return val

    def get_configured_provider_names(self) -> list[str]:
        active: list[str] = []
        for p in self.providers:
            if not p.requires_key or self.get_valid_api_key(p.env_key):
                active.append(p.name)
        return active

    def get_all_loaded_secrets(self) -> list[str]:
        secrets: list[str] = []
        for p in self.providers:
            val = self.get_valid_api_key(p.env_key)
            if val and val not in secrets:
                secrets.append(val)
        return secrets

    def get_secret_env_keys(self) -> set[str]:
        keys = {p.env_key for p in self.providers if p.env_key}
        keys.update(
            {
                "GEMINI_API_KEY",
                "GROQ_API_KEY",
                "NVIDIA_API_KEY",
                "OPENROUTER_API_KEY",
                "ANTHROPIC_API_KEY",
                "OPENAI_API_KEY",
                "CUSTOM_LLM_API_KEY",
            }
        )
        for env_name in os.environ:
            upper = env_name.upper()
            if any(tok in upper for tok in ("API_KEY", "SECRET", "PASSWORD", "AUTH_TOKEN", "PRIVATE_KEY")):
                keys.add(env_name)
        return keys

    def mask_secrets(self, text: Any) -> str:
        safe = str(text)
        for secret in self.get_all_loaded_secrets():
            if len(secret) >= 6:
                safe = safe.replace(secret, "***REDACTED_KEY***")
        for pat in SECRET_PATTERNS:
            if pat.groups >= 2:
                safe = pat.sub(lambda m: f"{m.group(1)}=***REDACTED***", safe)
            else:
                safe = pat.sub("***REDACTED_KEY***", safe)
        return safe

    def load_discovered_overrides(self) -> None:
        if not self.discovered_models_file.is_file():
            return
        try:
            saved = json.loads(self.discovered_models_file.read_text(encoding="utf-8"))
            if not isinstance(saved, dict):
                return
        except (OSError, json.JSONDecodeError):
            return

        for prov in self.providers:
            p_saved = saved.get(prov.name)
            if not isinstance(p_saved, dict):
                continue
            heavy_extra = p_saved.get("heavy")
            light_extra = p_saved.get("light")
            if isinstance(heavy_extra, list) and heavy_extra:
                prov.heavy_models = list(
                    dict.fromkeys([str(m) for m in heavy_extra if m] + prov.heavy_models)
                )
            if isinstance(light_extra, list) and light_extra:
                prov.light_models = list(
                    dict.fromkeys([str(m) for m in light_extra if m] + prov.light_models)
                )

    def save_discovered_overrides(
        self, provider_name: str, heavy: list[str], light: list[str]
    ) -> None:
        data: dict[str, Any] = {}
        if self.discovered_models_file.is_file():
            try:
                raw = json.loads(self.discovered_models_file.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    data = raw
            except (OSError, json.JSONDecodeError):
                data = {}

        clean_heavy = list(dict.fromkeys(str(m) for m in heavy if m))[:8]
        clean_light = list(dict.fromkeys(str(m) for m in light if m))[:8]
        data[provider_name] = {"heavy": clean_heavy, "light": clean_light}
        try:
            self.discovered_models_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.discovered_models_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            tmp.replace(self.discovered_models_file)
        except OSError:
            pass

        prov = self.get_provider(provider_name)
        if prov is not None:
            if clean_heavy:
                prov.heavy_models = list(clean_heavy)
            if clean_light:
                prov.light_models = list(clean_light)

    def reload_env(self) -> None:
        load_env_file(self.env_file, override=True)

    def update_env_values(self, updates: dict[str, str]) -> None:
        """Safely update .env preserving comments and enforcing chmod 600."""
        existing_lines: list[str] = []
        if self.env_file.is_file():
            try:
                existing_lines = self.env_file.read_text(encoding="utf-8").splitlines()
            except OSError:
                existing_lines = []

        updated_keys: set[str] = set()
        new_lines: list[str] = []
        for line in existing_lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                new_lines.append(line)
                continue
            key = stripped.split("=", 1)[0].strip()
            if key in updates:
                new_lines.append(f"{key}={updates[key]}")
                updated_keys.add(key)
            else:
                new_lines.append(line)

        for key, value in updates.items():
            if key not in updated_keys:
                new_lines.append(f"{key}={value}")

        self.env_file.parent.mkdir(parents=True, exist_ok=True)
        self.env_file.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        try:
            os.chmod(self.env_file, 0o600)
        except OSError:
            pass
        for key, value in updates.items():
            os.environ[key] = value

    def scrubbed_subprocess_env(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        """Return a copy of os.environ with all API keys and secrets stripped."""
        secret_keys = self.get_secret_env_keys()
        env = {k: v for k, v in os.environ.items() if k not in secret_keys}
        if extra:
            env.update(extra)
        return env
