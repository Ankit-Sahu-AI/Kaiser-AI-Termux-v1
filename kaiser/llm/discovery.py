"""Live free-model auto-discovery & ranking across LLM providers (zero mandatory deps)."""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Any

from kaiser.config import KaiserConfig, ProviderSpec

try:
    import requests as _requests
except ImportError:
    _requests = None

# Non-chat / TTS / STT / image / embed / safety / scientific models to ALWAYS skip
SKIP_MODEL_TOKENS: tuple[str, ...] = (
    "whisper", "tts", "audio", "speech", "voice", "orpheus", "canopylabs",
    "playai", "parakeet", "canary", "magpie", "riva", "transcribe", "studiovoice",
    "native-audio", "live",
    "imagen", "image", "flash-image", "pro-image", "veo", "lyria",
    "diffusion", "flux", "sdxl", "deplot", "neva", "kosmos", "paligemma",
    "vila", "cosmos", "clip", "trellis", "ocr", "parse",
    "embed", "embedding", "nv-embed", "rerank", "retriever", "nemoretriever",
    "reward", "moderation", "guard", "safeguard", "shield", "safety",
    "aqa", "bison", "gecko", "robotics", "computer-use", "deep-research",
    "alphafold", "molmim", "genmol", "corrdiff", "fourcastnet",
    "allam", "compound", "vision-preview",
)

# Boundary-aware regex so "120b" is NEVER falsely matched as "20b"
LIGHT_MODEL_RE = re.compile(
    r"(?:lite|mini|nano|instant|haiku|(?<!\d)(?:0\.5b|0\.6b|1\.5b|1\.7b|1b|2b|3b|4b|7b|8b|9b|12b|14b|20b|26b)(?!\d))",
    re.IGNORECASE,
)


def is_chat_model_id(provider_name: str, model_id: str) -> bool:
    """Filter strictly to text/chat/coding models."""
    mid = model_id.strip()
    low = mid.lower()
    if not mid or any(tok in low for tok in SKIP_MODEL_TOKENS):
        return False
    if provider_name == "openrouter":
        return mid == "openrouter/free" or low.endswith(":free")
    if provider_name == "gemini":
        blocked_pro = (
            "ultra", "neon", "pro-exp", "2.5-pro", "3-pro",
            "3.1-pro", "3.5-pro", "4-pro", "pro-latest", "customtools",
        )
        if any(p in low for p in blocked_pro):
            return False
        return "gemini" in low or "gemma" in low
    return True


def model_rank(provider_name: str, model_id: str) -> tuple[int, str]:
    """Rank higher-capability chat/coding models first."""
    low = model_id.lower()
    if provider_name == "gemini":
        preferred = (
            "gemini-2.5-flash",
            "gemini-3-flash-preview",
            "gemini-flash-latest",
            "gemma-4-31b-it",
            "gemini-2.5-flash-lite",
            "gemini-3.1-flash-lite",
            "gemini-flash-lite-latest",
            "gemma-4-26b-a4b-it",
        )
        for i, name in enumerate(preferred):
            if low == name:
                return (i, low)
        if "flash" in low and "lite" not in low:
            return (10, low)
        if "flash-lite" in low:
            return (12, low)
        if "gemma" in low:
            return (15, low)
        return (20, low)

    if provider_name == "groq":
        preferred_tokens = ("llama-3.3-70b", "gpt-oss-120b", "qwen3-32b", "kimi", "llama-3.1-8b", "gpt-oss-20b")
        for i, tok in enumerate(preferred_tokens):
            if tok in low:
                return (i, low)
        return (15, low)

    if provider_name == "nvidia":
        if any(t in low for t in ("coder", "instruct", "deepseek", "qwen", "llama-3.3", "gpt-oss")):
            return (0, low)
        if any(t in low for t in ("llama", "mistral", "gemma", "nemotron")):
            return (1, low)
        return (5, low)

    if provider_name == "openrouter":
        if model_id == "openrouter/free":
            return (-1, low)
        if any(t in low for t in ("qwen3-235b", "deepseek-r1", "deepseek-chat", "llama-3.3-70b", "coder")):
            return (0, low)
        if any(t in low for t in ("gemma-4", "gemma-3", "llama", "mistral", "nemotron", "qwen")):
            return (1, low)
        if any(t in low for t in ("1.7b", "0.5b", "1b", "lfm", "flint", "recursive")):
            return (9, low)
        return (4, low)

    return (5, low)


def split_heavy_light(model_ids: list[str]) -> tuple[list[str], list[str]]:
    heavy: list[str] = []
    light: list[str] = []
    for mid in model_ids:
        if LIGHT_MODEL_RE.search(mid):
            light.append(mid)
        else:
            heavy.append(mid)
    if not heavy:
        heavy = list(light)
    if not light:
        light = list(heavy)
    return heavy, light


def _http_get_json(url: str, headers: dict[str, str], timeout: int = 20) -> tuple[dict[str, Any] | None, int, str]:
    """HTTP GET returning JSON using requests if installed, else stdlib urllib."""
    if _requests is not None:
        resp = _requests.get(url, headers=headers, timeout=timeout)
        if resp.status_code == 200:
            return resp.json(), 200, ""
        return None, resp.status_code, resp.text[:120]

    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200))
            body = resp.read().decode("utf-8", errors="replace")
            if status == 200:
                return json.loads(body), 200, ""
            return None, status, body[:120]
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8", errors="replace") if err.fp else str(err)
        return None, int(err.code), body[:120]


class ModelDiscovery:
    """Discovers and persists live free-tier chat models per provider."""

    def __init__(self, config: KaiserConfig) -> None:
        self.config = config
        self.errors: dict[str, str] = {}

    def _fetch_models_list(self, url: str, headers: dict[str, str], timeout: int = 20) -> tuple[list[dict[str, Any]] | None, str]:
        last_err = ""
        for attempt in range(2):
            try:
                payload, status, text = _http_get_json(url, headers=headers, timeout=timeout)
                if status == 200 and isinstance(payload, dict):
                    raw_list = payload.get("data") or payload.get("models") or []
                    if isinstance(raw_list, list):
                        return raw_list, ""
                    return None, "Unexpected JSON format"
                snippet = self.config.mask_secrets(text).replace("\n", " ")[:90]
                last_err = f"HTTP {status}: {snippet}"
                if status in (400, 401, 403, 404):
                    break
            except Exception as err:
                last_err = f"{type(err).__name__}: {self.config.mask_secrets(str(err))[:90]}"
            if attempt == 0:
                time.sleep(0.8)
        return None, last_err

    def discover_provider(self, provider: ProviderSpec) -> tuple[list[str], list[str]]:
        name = provider.name
        if provider.protocol == "anthropic":
            return list(provider.heavy_models), list(provider.light_models)

        api_key = self.config.get_valid_api_key(provider.env_key)
        if provider.requires_key and not api_key:
            self.errors[name] = "No valid API key"
            return [], []

        bearer_headers = dict(provider.extra_headers)
        if api_key:
            bearer_headers["Authorization"] = f"Bearer {api_key}"

        endpoints: list[tuple[str, dict[str, str]]] = []
        if name == "gemini" and provider.native_base_url:
            endpoints.append((provider.native_base_url.rstrip("/") + "/models", {"x-goog-api-key": api_key}))
        endpoints.append((provider.base_url.rstrip("/") + "/models", bearer_headers))

        found_ids: list[str] = []
        raw_total = 0
        errors: list[str] = []

        for url, req_headers in endpoints:
            raw_list, err = self._fetch_models_list(url, req_headers)
            if err:
                errors.append(err)
                continue
            raw_total = len(raw_list or [])
            for item in raw_list or []:
                if not isinstance(item, dict):
                    continue
                mid = str(item.get("id") or item.get("name") or "").strip()
                if mid.startswith("models/"):
                    mid = mid[len("models/") :]
                if is_chat_model_id(name, mid):
                    found_ids.append(mid)
            if found_ids:
                break

        if not found_ids:
            uniq_errors = list(dict.fromkeys(errors))
            self.errors[name] = " | ".join(uniq_errors) if uniq_errors else f"0 usable chat models (raw={raw_total})"
            return [], []

        self.errors.pop(name, None)
        unique_ids = sorted(dict.fromkeys(found_ids), key=lambda m: model_rank(name, m))
        if name == "openrouter":
            unique_ids = ["openrouter/free"] + [m for m in unique_ids if m != "openrouter/free"]

        heavy, light = split_heavy_light(unique_ids)
        if name == "openrouter":
            heavy = ["openrouter/free"] + [m for m in heavy if m != "openrouter/free"]
            light = ["openrouter/free"] + [m for m in light if m != "openrouter/free"]

        self.config.save_discovered_overrides(name, heavy, light)
        return heavy[:8], light[:8]

    def discover_all(self) -> str:
        lines = ["🔎 Live Free Models Discovery:"]
        any_found = False
        for prov in self.config.providers:
            if prov.requires_key and not self.config.get_valid_api_key(prov.env_key):
                lines.append(f"  • {prov.name}: (no API key)")
                continue
            heavy, light = self.discover_provider(prov)
            if heavy or light:
                any_found = True
                lines.append(f"  • {prov.name} ✅")
                lines.append(f"      H: {', '.join(heavy[:3]) if heavy else 'none'}")
                lines.append(f"      L: {', '.join(light[:3]) if light else 'none'}")
            else:
                reason = self.errors.get(prov.name, "unknown error")
                lines.append(f"  • {prov.name} ⚠️ {reason}")
                fb = ", ".join(prov.heavy_models[:2]) if prov.heavy_models else "none"
                lines.append(f"      fallback: {fb}")
        if any_found:
            lines.append(f"💾 Clean list saved to `{self.config.discovered_models_file.name}`")
        return "\n".join(lines)
