"""
llm_client.py — Kaiser AI Zero-Crash Multi-Provider + Multi-Model Fallback Engine (v2.2):
- Smart `/discover` filtering: blocks TTS/audio/image/embed/rerank/guard models (including Groq orpheus!).
- Gemini discovery checks native `v1beta/models` FIRST with fresh `requests.get()` + exact error reporting.
- Fixed heavy/light size regex so `120b` stays HEAVY (never falsely matched as `20b` light).
- OpenRouter keeps `openrouter/free` locked at #1 and drops exhausted daily-limit providers immediately (1h skip).
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any

import requests
from openai import APIConnectionError, APIStatusError, OpenAI, RateLimitError

from config import (
    CACHE_FILE,
    COOLDOWN_SECONDS,
    PROVIDERS,
    REQUEST_TIMEOUT_SECONDS,
    RETRY_429_WAIT_SECONDS,
    get_valid_api_key,
    mask_secrets,
    save_discovered_overrides,
)
from ui import UI
from usage import UsageTracker

# Non-chat / TTS / STT / image / embed / safety / scientific models to ALWAYS skip
_SKIP_MODEL_TOKENS: tuple[str, ...] = (
    # Audio / Speech / TTS / STT (including Groq canopylabs/orpheus & playai!)
    "whisper", "tts", "audio", "speech", "voice", "orpheus", "canopylabs",
    "playai", "parakeet", "canary", "magpie", "riva", "transcribe", "studiovoice",
    "native-audio", "live",
    # Image / Video / Diffusion / Multimodal non-chat
    "imagen", "image", "flash-image", "pro-image", "veo", "lyria",
    "diffusion", "flux", "sdxl", "deplot", "neva", "kosmos", "paligemma",
    "vila", "cosmos", "clip", "trellis", "ocr", "parse",
    # Embeddings / Rerank / Guards / Safety / Specialty
    "embed", "embedding", "nv-embed", "rerank", "retriever", "nemoretriever",
    "reward", "moderation", "guard", "safeguard", "shield", "safety",
    "aqa", "bison", "gecko", "robotics", "computer-use", "deep-research",
    "alphafold", "molmim", "genmol", "corrdiff", "fourcastnet",
    "allam", "compound", "vision-preview",
)

# Word/digit boundary regex so "120b" does NOT match "20b"
_LIGHT_MODEL_RE = re.compile(
    r"(?:lite|mini|nano|instant|(?<!\d)(?:0\.5b|1\.7b|1b|2b|3b|4b|7b|8b|9b|12b|20b|26b)(?!\d))",
    re.IGNORECASE,
)

# Last discovery error per provider (so /discover prints real reason instead of silence)
DISCOVERY_ERRORS: dict[str, str] = {}


class ResponseCache:
    """Identical prompts ko local JSON file me cache karta hai taaki free quota bache."""

    def __init__(self, filepath: Path = CACHE_FILE, max_entries: int = 300) -> None:
        self.filepath = filepath
        self.max_entries = max_entries
        self.store: dict[str, dict[str, Any]] = self._load()

    def _load(self) -> dict[str, dict[str, Any]]:
        if not self.filepath.exists():
            return {}
        try:
            raw = json.loads(self.filepath.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
        except (OSError, json.JSONDecodeError):
            pass
        return {}

    def _save(self) -> None:
        try:
            if len(self.store) > self.max_entries:
                keys_to_keep = list(self.store.keys())[-self.max_entries :]
                self.store = {k: self.store[k] for k in keys_to_keep}
            self.filepath.write_text(
                json.dumps(self.store, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass

    def make_key(self, tier: str, messages: list[dict[str, Any]], use_tools: bool) -> str:
        payload = json.dumps(
            {"tier": tier, "messages": messages, "use_tools": use_tools},
            sort_keys=True,
            ensure_ascii=False,
            default=str,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def get(self, key: str) -> dict[str, Any] | None:
        return self.store.get(key)

    def set(self, key: str, value: dict[str, Any]) -> None:
        self.store[key] = value
        self._save()


def pick_tier(user_prompt: str, forced_tier: str = "auto") -> str:
    """Task ke hisaab se primary tier ('heavy' ya 'light') choose karta hai."""
    if forced_tier in ("heavy", "light"):
        return forced_tier

    text = user_prompt.lower().strip()
    light_keywords = (
        "summarize", "summary", "classify", "extract", "translate",
        "meaning", "short", "hi", "hii", "hello", "hlo", "hey",
        "kaise ho", "kya haal", "thanks", "shukriya", "ok", "okay",
    )
    heavy_keywords = (
        "code", "python", "script", "build", "create", "fix", "debug",
        "plan", "design", "file", "folder", "read", "write", "run",
        "search", "app", "open", "shell", "termux", "project", "banao",
        "website", "server", "html", "react", "api", "agent", "install",
    )

    if any(k in text for k in heavy_keywords) or len(text) > 120:
        return "heavy"
    if any(k in text for k in light_keywords) and len(text) <= 120:
        return "light"
    return "heavy"


def _is_chat_model_id(provider_name: str, model_id: str) -> bool:
    """Strict filter: sirf chat/text/coding models allow karta hai (no TTS/image/embed/guard)."""
    mid = model_id.strip()
    low = mid.lower()
    if not mid or any(tok in low for tok in _SKIP_MODEL_TOKENS):
        return False

    if provider_name == "openrouter":
        return mid == "openrouter/free" or low.endswith(":free")

    if provider_name == "gemini":
        if any(p in low for p in ("ultra", "neon", "pro-exp", "2.5-pro", "3-pro", "3.1-pro", "3.5-pro", "4-pro", "pro-latest", "customtools")):
            return False
        return "gemini" in low or "gemma" in low

    return True


def _model_rank(provider_name: str, model_id: str) -> tuple[int, str]:
    """Best coding/chat models ko upar rank karta hai."""
    low = model_id.lower()

    if provider_name == "gemini":
        preferred = (
            "gemini-3-flash-preview",
            "gemini-2.5-flash",
            "gemini-flash-latest",
            "gemma-4-31b-it",
            "gemini-3.1-flash-lite",
            "gemini-flash-lite-latest",
            "gemini-2.5-flash-lite",
            "gemma-4-26b-a4b-it",
        )
        for i, p in enumerate(preferred):
            if low == p:
                return (i, low)
        if "flash" in low and "lite" not in low:
            return (10, low)
        if "flash-lite" in low:
            return (12, low)
        if "gemma" in low:
            return (15, low)
        return (20, low)

    if provider_name == "groq":
        preferred_tokens = ("gpt-oss-120b", "llama-3.3-70b", "qwen3-32b", "kimi", "llama-3.1-8b", "gpt-oss-20b")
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


def _split_heavy_light(model_ids: list[str]) -> tuple[list[str], list[str]]:
    heavy: list[str] = []
    light: list[str] = []
    for mid in model_ids:
        if _LIGHT_MODEL_RE.search(mid):
            light.append(mid)
        else:
            heavy.append(mid)

    if not heavy:
        heavy = list(light)
    if not light:
        light = list(heavy)
    return heavy, light


def _fetch_models_json(url: str, headers: dict[str, str], timeout: int = 20) -> tuple[list[dict[str, Any]] | None, str]:
    """Fresh HTTP GET (no stale keep-alive sockets on Termux) with 1 quick retry."""
    last_err = ""
    for attempt in range(2):
        try:
            resp = requests.get(url, headers=headers, timeout=timeout)
            if resp.status_code == 200:
                payload = resp.json()
                raw_list = payload.get("data") or payload.get("models") or []
                if isinstance(raw_list, list):
                    return raw_list, ""
                return None, "Unexpected JSON format"
            snippet = mask_secrets(resp.text).replace("\n", " ")[:90]
            last_err = f"HTTP {resp.status_code}: {snippet}"
            if resp.status_code in (400, 401, 403, 404):
                break
        except Exception as err:
            last_err = f"{type(err).__name__}: {mask_secrets(str(err))[:90]}"
        if attempt == 0:
            time.sleep(1)
    return None, last_err


def discover_provider_models(provider: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Live `/models` endpoint se clean, ranked free chat models fetch karta hai."""
    name = provider["name"]
    api_key = get_valid_api_key(provider["env_key"])
    if not api_key:
        DISCOVERY_ERRORS[name] = "No valid API key"
        return [], []

    bearer_headers = {"Authorization": f"Bearer {api_key}"}
    if provider.get("extra_headers"):
        bearer_headers.update(provider["extra_headers"])

    # Gemini: check proven native v1beta/models FIRST, then OpenAI-compat /models
    endpoints: list[tuple[str, dict[str, str]]] = []
    if name == "gemini" and provider.get("native_base_url"):
        endpoints.append(
            (provider["native_base_url"].rstrip("/") + "/models", {"x-goog-api-key": api_key})
        )
    endpoints.append((provider["base_url"].rstrip("/") + "/models", bearer_headers))

    found_ids: list[str] = []
    raw_total = 0
    errors: list[str] = []

    for url, req_headers in endpoints:
        raw_list, err = _fetch_models_json(url, req_headers)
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
            if _is_chat_model_id(name, mid):
                found_ids.append(mid)
        if found_ids:
            break

    if not found_ids:
        uniq_errors = list(dict.fromkeys(errors))
        DISCOVERY_ERRORS[name] = " | ".join(uniq_errors) if uniq_errors else f"0 usable chat models (raw={raw_total})"
        return [], []

    DISCOVERY_ERRORS.pop(name, None)

    unique_ids = list(dict.fromkeys(found_ids))
    unique_ids.sort(key=lambda m: _model_rank(name, m))

    if name == "openrouter":
        unique_ids = ["openrouter/free"] + [m for m in unique_ids if m != "openrouter/free"]

    heavy, light = _split_heavy_light(unique_ids)
    if name == "openrouter":
        heavy = ["openrouter/free"] + [m for m in heavy if m != "openrouter/free"]
        light = ["openrouter/free"] + [m for m in light if m != "openrouter/free"]

    save_discovered_overrides(name, heavy, light)
    return heavy[:8], light[:8]


def _fmt_models(models: list[str], limit: int = 3) -> str:
    if not models:
        return "none"
    return ", ".join(models[:limit])


def discover_all_providers() -> str:
    """Compact mobile-friendly `/discover` printout with exact error diagnostics."""
    lines = ["🔎 Live Free Models Discovery:"]
    any_found = False
    for prov in PROVIDERS:
        name = prov["name"]
        if not get_valid_api_key(prov["env_key"]):
            lines.append(f"  • {name}: (no API key)")
            continue
        heavy, light = discover_provider_models(prov)
        if heavy or light:
            any_found = True
            lines.append(f"  • {name} ✅")
            lines.append(f"      H: {_fmt_models(heavy)}")
            lines.append(f"      L: {_fmt_models(light)}")
        else:
            reason = DISCOVERY_ERRORS.get(name, "unknown error")
            lines.append(f"  • {name} ⚠️ {reason}")
            lines.append(f"      fallback: {_fmt_models(prov['models'].get('heavy', []), 2)}")
    if any_found:
        lines.append("💾 Clean list `discovered_models.json` me save ho gayi!")
    return "\n".join(lines)


class LLMClient:
    """Zero-Crash Multi-Provider + Multi-Model (Heavy -> Light) Free-Tier Router."""

    def __init__(self, usage_tracker: UsageTracker) -> None:
        self.usage = usage_tracker
        self.cache = ResponseCache()
        self.cooldowns: dict[tuple[str, str], float] = {}
        # Account-wide daily limit (e.g. OpenRouter free-models-per-day) -> skip whole provider 1h
        self.provider_cooldowns: dict[str, float] = {}
        self._clients: dict[str, OpenAI] = {}
        self._auto_discovered: set[str] = set()

    def reset_clients(self) -> None:
        self._clients.clear()
        self.cooldowns.clear()
        self.provider_cooldowns.clear()
        self._auto_discovered.clear()

    def _get_client(self, provider: dict[str, Any]) -> OpenAI | None:
        name = provider["name"]
        api_key = get_valid_api_key(provider["env_key"])
        if not api_key:
            return None

        if name not in self._clients:
            client_kwargs: dict[str, Any] = {
                "api_key": api_key,
                "base_url": provider["base_url"],
                "timeout": REQUEST_TIMEOUT_SECONDS,
                "default_headers": provider.get("extra_headers") or None,
                "max_retries": 0,
            }
            try:
                import httpx
                client_kwargs["http_client"] = httpx.Client(
                    http2=False,
                    timeout=REQUEST_TIMEOUT_SECONDS,
                    follow_redirects=True,
                )
            except Exception:
                pass
            self._clients[name] = OpenAI(**client_kwargs)
        return self._clients[name]

    def _is_on_cooldown(self, provider_name: str, model_id: str) -> bool:
        return time.time() < self.cooldowns.get((provider_name, model_id), 0.0)

    def _set_cooldown(self, provider_name: str, model_id: str, seconds: int | None = None) -> None:
        wait = COOLDOWN_SECONDS if seconds is None else seconds
        self.cooldowns[(provider_name, model_id)] = time.time() + wait

    def _is_rate_limit_error(self, err: Exception) -> bool:
        if isinstance(err, RateLimitError):
            return True
        if isinstance(err, APIStatusError) and getattr(err, "status_code", None) == 429:
            return True
        return "429" in str(err)

    def _is_daily_limit_error(self, err: Exception) -> bool:
        msg = str(err).lower()
        markers = (
            "free-models-per-day",
            "requests per day",
            "daily limit",
            "daily quota",
            "per-day",
            "insufficient_quota",
            "exceeded your current quota",
        )
        return any(m in msg for m in markers)

    def _is_not_found_error(self, err: Exception) -> bool:
        status = getattr(err, "status_code", None)
        msg = str(err).lower()
        return status == 404 or "does not exist" in msg or "unavailable for free" in msg

    def _is_tool_unsupported_error(self, err: Exception) -> bool:
        msg = str(err).lower()
        markers = (
            "tool", "function", "not support", "unsupported",
            "not enabled", "invalid_request_error", "does not support",
        )
        status = getattr(err, "status_code", None)
        return status in (400, 404, 422) and any(m in msg for m in markers)

    def _format_short_error(self, err: Exception) -> str:
        if isinstance(err, APIConnectionError):
            cause = getattr(err, "__cause__", None) or getattr(err, "__context__", None)
            detail = f"{type(cause).__name__}: {cause}" if cause else str(err)
            return mask_secrets(f"Connection error ({detail})").splitlines()[0][:120]
        return mask_secrets(str(err)).splitlines()[0][:120]

    def _extract_text_content(self, raw_content: Any) -> str:
        if raw_content is None:
            return ""
        if isinstance(raw_content, str):
            return raw_content.strip()
        if isinstance(raw_content, list):
            parts: list[str] = []
            for item in raw_content:
                if isinstance(item, dict) and item.get("text"):
                    parts.append(str(item["text"]))
                elif isinstance(item, str):
                    parts.append(item)
            return "\n".join(parts).strip()
        return str(raw_content).strip()

    def _normalize_response(
        self,
        raw_response: Any,
        provider_name: str,
        model_id: str,
        tier: str,
        mode: str,
    ) -> dict[str, Any]:
        choices = getattr(raw_response, "choices", None)
        if not choices:
            raise ValueError("API response me choices khali hain.")

        msg = choices[0].message
        tool_calls_list: list[dict[str, Any]] = []
        if getattr(msg, "tool_calls", None):
            for idx, tc in enumerate(msg.tool_calls):
                tool_calls_list.append(
                    {
                        "id": getattr(tc, "id", None) or f"call_{idx}",
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments or "{}",
                        },
                    }
                )

        return {
            "content": self._extract_text_content(getattr(msg, "content", None)),
            "tool_calls": tool_calls_list,
            "provider": provider_name,
            "model": model_id,
            "tier": tier,
            "mode": mode,
            "cached": False,
        }

    def _call_gemini_native_requests(
        self,
        provider: dict[str, Any],
        model_id: str,
        json_fallback_messages: list[dict[str, Any]],
        tier: str,
    ) -> dict[str, Any]:
        api_key = get_valid_api_key(provider["env_key"])
        native_base = provider.get("native_base_url", "https://generativelanguage.googleapis.com/v1beta")
        url = f"{native_base.rstrip('/')}/models/{model_id}:generateContent"

        sys_text = ""
        contents: list[dict[str, Any]] = []
        for m in json_fallback_messages:
            role = m.get("role", "user")
            text = str(m.get("content") or "").strip()
            if not text:
                continue
            if role == "system":
                sys_text = (sys_text + "\n" + text).strip()
                continue
            g_role = "model" if role == "assistant" else "user"
            if contents and contents[-1]["role"] == g_role:
                contents[-1]["parts"][0]["text"] += "\n\n" + text
            else:
                contents.append({"role": g_role, "parts": [{"text": text}]})

        if not contents:
            contents = [{"role": "user", "parts": [{"text": "Hello"}]}]

        if model_id.startswith("gemma-") and sys_text:
            contents[0]["parts"][0]["text"] = f"[SYSTEM]\n{sys_text}\n\n[USER]\n" + contents[0]["parts"][0]["text"]
            payload: dict[str, Any] = {"contents": contents, "generationConfig": {"temperature": 0.25}}
        else:
            payload = {"contents": contents, "generationConfig": {"temperature": 0.25}}
            if sys_text:
                payload["system_instruction"] = {"parts": [{"text": sys_text}]}

        resp = requests.post(
            url,
            headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
            json=payload,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        if resp.status_code == 429 and "per day" not in resp.text.lower():
            UI.log("429", f"gemini/{model_id} native rate-limit -> {RETRY_429_WAIT_SECONDS}s retry...", UI.YELLOW)
            time.sleep(RETRY_429_WAIT_SECONDS)
            resp = requests.post(
                url,
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                json=payload,
                timeout=REQUEST_TIMEOUT_SECONDS,
            )

        if resp.status_code != 200:
            err_body = mask_secrets(resp.text)[:120].replace("\n", " ")
            raise RuntimeError(f"Gemini native HTTP {resp.status_code}: {err_body}")

        data = resp.json()
        cands = data.get("candidates") or []
        if not cands:
            raise RuntimeError("Gemini native response me candidates khali hain")
        parts = cands[0].get("content", {}).get("parts", [])
        reply_text = "".join(str(p.get("text", "")) for p in parts).strip()
        if not reply_text:
            raise RuntimeError("Gemini native blank response")

        return {
            "content": reply_text,
            "tool_calls": [],
            "provider": "gemini",
            "model": model_id,
            "tier": tier,
            "mode": "json_fallback",
            "cached": False,
        }

    def _send_once(
        self,
        client: OpenAI,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
    ) -> Any:
        kwargs: dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "temperature": 0.2,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        return client.chat.completions.create(**kwargs)

    def _call_with_429_retry(
        self,
        provider_name: str,
        client: OpenAI,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
    ) -> Any:
        try:
            return self._send_once(client, model_id, messages, tools)
        except Exception as err:
            if self._is_rate_limit_error(err) and not self._is_daily_limit_error(err):
                UI.log(
                    "429",
                    f"{provider_name}/{model_id} rate-limited -> {RETRY_429_WAIT_SECONDS}s wait + 1 retry...",
                    UI.YELLOW,
                )
                time.sleep(RETRY_429_WAIT_SECONDS)
                return self._send_once(client, model_id, messages, tools)
            raise

    def _build_candidate_queue(
        self,
        configured_providers: list[dict[str, Any]],
        primary_tier: str,
    ) -> list[tuple[dict[str, Any], str, str]]:
        secondary_tier = "light" if primary_tier == "heavy" else "heavy"
        queue: list[tuple[dict[str, Any], str, str]] = []
        seen: set[tuple[str, str]] = set()

        for tier_name in (primary_tier, secondary_tier):
            for prov in configured_providers:
                models_for_tier = prov["models"].get(tier_name, [])
                if isinstance(models_for_tier, str):
                    models_for_tier = [models_for_tier]
                for mid in models_for_tier:
                    if not _is_chat_model_id(prov["name"], mid):
                        continue
                    key = (prov["name"], mid)
                    if key not in seen:
                        seen.add(key)
                        queue.append((prov, mid, tier_name))
        return queue

    def chat(
        self,
        messages: list[dict[str, Any]],
        tier: str = "heavy",
        tools: list[dict[str, Any]] | None = None,
        json_fallback_messages: list[dict[str, Any]] | None = None,
        use_cache: bool = True,
    ) -> dict[str, Any]:
        cache_key = self.cache.make_key(tier, messages, bool(tools))
        if use_cache:
            cached = self.cache.get(cache_key)
            if cached:
                UI.log(
                    "CACHE",
                    f"Answered by {cached['provider']}/{cached['model']} ({cached.get('tier', tier)}) [0 quota]",
                    UI.GREEN,
                )
                result = dict(cached)
                result["cached"] = True
                return result

        configured_providers = [p for p in PROVIDERS if self._get_client(p) is not None]
        if not configured_providers:
            raise RuntimeError(
                "Koi bhi valid API key set nahi hai! `/key` command chalao ya `.env` me key daalo."
            )

        for prov in configured_providers:
            p_name = prov["name"]
            if (
                not prov["models"].get("heavy")
                and not prov["models"].get("light")
                and p_name not in self._auto_discovered
                and time.time() >= self.provider_cooldowns.get(p_name, 0.0)
            ):
                self._auto_discovered.add(p_name)
                UI.log("DISCOVER", f"{p_name} ke live free models auto-fetch kar raha hoon...", UI.MAGENTA)
                d_heavy, d_light = discover_provider_models(prov)
                if d_heavy or d_light:
                    UI.log("DISCOVER", f"{p_name}: {len(d_heavy)} heavy, {len(d_light)} light ready!", UI.GREEN)

        queue = self._build_candidate_queue(configured_providers, primary_tier=tier)
        non_blocked = [
            (p, m, t) for p, m, t in queue if time.time() >= self.provider_cooldowns.get(p["name"], 0.0)
        ]
        if non_blocked and all(self._is_on_cooldown(p["name"], m) for p, m, _ in non_blocked):
            UI.log("COOLDOWN", "Saare models cooldown me the — fresh reset karke retry...", UI.YELLOW)
            self.cooldowns.clear()

        errors: list[str] = []
        attempted: set[tuple[str, str]] = set()
        idx = 0

        while idx < len(queue):
            prov, model_id, active_tier = queue[idx]
            idx += 1
            name = prov["name"]

            if (
                (name, model_id) in attempted
                or self._is_on_cooldown(name, model_id)
                or time.time() < self.provider_cooldowns.get(name, 0.0)
            ):
                continue
            attempted.add((name, model_id))

            client = self._get_client(prov)
            if client is None:
                continue

            tier_badge = active_tier.upper() if active_tier == tier else f"{active_tier.upper()} FALLBACK"
            UI.log("MODEL", f"Trying {name}/{model_id} [{tier_badge}]...", UI.CYAN)
            t0 = time.time()

            try:
                raw = self._call_with_429_retry(name, client, model_id, messages, tools)
                result = self._normalize_response(raw, name, model_id, active_tier, mode="native_tools")
                self.usage.record(name)
                if use_cache:
                    self.cache.set(cache_key, result)
                UI.log("OK", f"{name}/{model_id} answered in {time.time() - t0:.1f}s", UI.GREEN)
                return result

            except Exception as err:
                if tools and json_fallback_messages and self._is_tool_unsupported_error(err):
                    UI.log("FALLBACK", f"{name}/{model_id} tools unsupported -> JSON mode...", UI.YELLOW)
                    try:
                        raw_fb = self._call_with_429_retry(
                            name, client, model_id, json_fallback_messages, tools=None
                        )
                        result = self._normalize_response(
                            raw_fb, name, model_id, active_tier, mode="json_fallback"
                        )
                        self.usage.record(name)
                        if use_cache:
                            self.cache.set(cache_key, result)
                        UI.log("OK", f"{name}/{model_id} [JSON-MODE] in {time.time() - t0:.1f}s", UI.GREEN)
                        return result
                    except Exception as fb_err:
                        err = fb_err

                if name == "gemini" and isinstance(err, APIConnectionError) and json_fallback_messages:
                    UI.log("NETFIX", "OpenAI endpoint drop -> Gemini native REST try kar raha hoon...", UI.YELLOW)
                    try:
                        result = self._call_gemini_native_requests(
                            prov, model_id, json_fallback_messages, active_tier
                        )
                        self.usage.record(name)
                        if use_cache:
                            self.cache.set(cache_key, result)
                        UI.log("OK", f"gemini/{model_id} [NATIVE-REST] in {time.time() - t0:.1f}s", UI.GREEN)
                        return result
                    except Exception as native_err:
                        err = native_err

                if self._is_daily_limit_error(err):
                    self.provider_cooldowns[name] = time.time() + 3600
                    short_err = self._format_short_error(err)
                    UI.log("SKIP", f"{name} daily quota full -> 1h skip!", UI.RED)
                    errors.append(f"{name}: daily quota full ({short_err})")
                    continue

                if self._is_not_found_error(err) and name not in self._auto_discovered:
                    self._auto_discovered.add(name)
                    UI.log("DISCOVER", f"{name}/{model_id} 404 -> live models refresh...", UI.MAGENTA)
                    new_heavy, new_light = discover_provider_models(prov)
                    discovered_list = (new_heavy + new_light) if tier == "heavy" else (new_light + new_heavy)
                    injected = 0
                    for d_mid in discovered_list[:6]:
                        if (name, d_mid) not in attempted:
                            d_tier = "heavy" if d_mid in new_heavy else "light"
                            queue.insert(idx + injected, (prov, d_mid, d_tier))
                            injected += 1
                    if injected:
                        UI.log("DISCOVER", f"{name}: {injected} clean live models queued!", UI.GREEN)

                cd = COOLDOWN_SECONDS * 3 if self._is_not_found_error(err) else COOLDOWN_SECONDS
                self._set_cooldown(name, model_id, seconds=cd)
                short_err = self._format_short_error(err)
                UI.log("SWITCH", f"{name}/{model_id} failed ({short_err}) -> next...", UI.RED)
                errors.append(f"{name}/{model_id}: {short_err}")

        raise RuntimeError("Saare heavy + light models fail ho gaye -> " + " | ".join(errors[-6:]))
