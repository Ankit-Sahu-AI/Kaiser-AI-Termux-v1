"""Termux & Android environment detection, wake-lock manager, and mobile helpers."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator


@dataclass(frozen=True)
class EnvironmentInfo:
    is_termux: bool
    is_android: bool
    python_version: str
    platform_info: str
    cpu_count: int
    has_termux_api: bool
    has_wake_lock: bool
    has_adb: bool
    has_storage_access: bool
    has_openai_sdk: bool
    has_requests: bool
    has_dotenv: bool
    has_httpx: bool


def is_termux() -> bool:
    prefix = os.getenv("PREFIX", "")
    return (
        "com.termux" in prefix
        or "TERMUX_VERSION" in os.environ
        or Path("/data/data/com.termux/files/usr").is_dir()
    )


def _has_module(name: str) -> bool:
    try:
        __import__(name)
        return True
    except ImportError:
        return False


def probe_environment() -> EnvironmentInfo:
    termux = is_termux()
    android = termux or ("ANDROID_ROOT" in os.environ) or Path("/system/build.prop").is_file()
    shared_storage = Path("/storage/emulated/0").is_dir() or (Path.home() / "storage" / "shared").is_dir()
    return EnvironmentInfo(
        is_termux=termux,
        is_android=android,
        python_version=f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        platform_info=platform.platform(),
        cpu_count=os.cpu_count() or 1,
        has_termux_api=shutil.which("termux-battery-status") is not None,
        has_wake_lock=shutil.which("termux-wake-lock") is not None,
        has_adb=shutil.which("adb") is not None,
        has_storage_access=shared_storage,
        has_openai_sdk=_has_module("openai"),
        has_requests=_has_module("requests"),
        has_dotenv=_has_module("dotenv"),
        has_httpx=_has_module("httpx"),
    )


def recommended_worker_count(configured_max: int = 3) -> int:
    """Choose a battery/RAM-friendly concurrency limit on mobile devices."""
    cpus = os.cpu_count() or 2
    if is_termux():
        return max(1, min(configured_max, 2))
    return max(1, min(configured_max, max(2, cpus)))


@contextmanager
def wake_lock(enabled: bool = True) -> Iterator[bool]:
    """Acquire Termux wake lock for long tasks and always release cleanly."""
    acquired = False
    if enabled and shutil.which("termux-wake-lock"):
        try:
            proc = subprocess.run(["termux-wake-lock"], timeout=5, capture_output=True)
            acquired = proc.returncode == 0
        except (OSError, subprocess.SubprocessError):
            acquired = False
    try:
        yield acquired
    finally:
        if acquired and shutil.which("termux-wake-unlock"):
            try:
                subprocess.run(["termux-wake-unlock"], timeout=5, capture_output=True)
            except (OSError, subprocess.SubprocessError):
                pass
