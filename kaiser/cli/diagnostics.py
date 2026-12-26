"""System health monitoring and environment diagnostics."""

from __future__ import annotations

import os

from kaiser import __version__
from kaiser.core.orchestrator import MasterOrchestrator
from kaiser.termux import probe_environment, recommended_worker_count


def run_diagnostics(orchestrator: MasterOrchestrator) -> str:
    env = probe_environment()
    cfg = orchestrator.config
    mem_stats = orchestrator.memory.store.stats()
    cache_stats = orchestrator.llm.cache.stats()
    configured = cfg.get_configured_provider_names()
    env_mode = "SECURE (0600)" if _is_env_secure(cfg.env_file) else "CHECK PERMS / MISSING"

    lines = [
        f"🩺 Kaiser AI v{__version__} System Diagnostics",
        "─" * 44,
        f"Python        : {env.python_version} ({env.platform_info})",
        f"Environment   : {'Termux (Android)' if env.is_termux else ('Android' if env.is_android else 'Linux/Desktop')}",
        f"CPU / Workers : {env.cpu_count} cores -> max {recommended_worker_count(cfg.max_concurrent_agents)} parallel agents",
        f"Termux Tools  : API={'yes' if env.has_termux_api else 'no'} | WakeLock={'yes' if env.has_wake_lock else 'no'} | ADB={'yes' if env.has_adb else 'no'} | Storage={'yes' if env.has_storage_access else 'no'}",
        f"Optional Deps : openai={'yes' if env.has_openai_sdk else 'stdlib'} | requests={'yes' if env.has_requests else 'stdlib'} | dotenv={'yes' if env.has_dotenv else 'stdlib'}",
        f"Providers     : {', '.join(configured) if configured else 'NONE configured'}",
        f"Env File      : {cfg.env_file.name} ({env_mode})",
        f"Access Policy : {'FULL PHONE + TERMUX' if cfg.allow_full_phone_access else 'SAFE WORKSPACE ONLY'}",
        f"Agents / Tools: {len(orchestrator.agents.names())} specialists / {len(orchestrator.tools.names())} tools",
        f"Memory DB     : {mem_stats['memories']} memories | {mem_stats['knowledge_chunks']} KB chunks | {mem_stats['session_messages']} session msgs | {mem_stats['executions']} runs | {mem_stats.get('managed_tasks', 0)} tasks",
        f"LLM Cache     : {cache_stats['entries']} entries (hits={cache_stats['hits']}, misses={cache_stats['misses']}, ttl={cache_stats['ttl_seconds']}s)",
        f"Cooldowns     : {len(orchestrator.llm.cooldowns)} model(s) | {len(orchestrator.llm.provider_cooldowns)} provider(s)",
        f"Safety        : Review={'on' if orchestrator.enable_review else 'off'} | UntrustedWrap=on | RedirectSSRF=on | FileLocks=on | MCP=opt-in",
    ]
    return "\n".join(lines)


def _is_env_secure(path) -> bool:
    if not path.is_file():
        return False
    try:
        mode = os.stat(path).st_mode & 0o777
        return (mode & 0o077) == 0
    except OSError:
        return False
