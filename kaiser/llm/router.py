"""Provider-independent ModelRouter with fallback, per-agent routing, retries, and streaming."""

from __future__ import annotations

import re
import threading
import time
from typing import Any, Callable

from kaiser.config import KaiserConfig, ProviderSpec
from kaiser.core.cancellation import CancellationToken
from kaiser.core.events import EventBus
from kaiser.llm.cache import ResponseCache
from kaiser.llm.context import trim_messages
from kaiser.llm.discovery import ModelDiscovery, is_chat_model_id
from kaiser.llm.providers import call_anthropic, call_gemini_native, call_openai_compat
from kaiser.llm.types import LLMResponse, ProviderError, StreamCallback
from kaiser.llm.usage import UsageTracker

# Word-boundary regexes fixing v1's substring bug ("hi" matching "this", "ok" matching "token").
_LIGHT_RE = re.compile(
    r"\b(?:hi|hii|hello|hey|hlo|thanks|thank you|shukriya|ok|okay|kaise ho|kya haal|"
    r"define|meaning|translate|summarize|summary|classify|short|quick)\b",
    re.IGNORECASE,
)
_HEAVY_RE = re.compile(
    r"\b(?:code|python|script|build|create|fix|debug|refactor|architect|plan|design|"
    r"file|folder|write|edit|run|shell|termux|project|banao|website|server|html|react|"
    r"api|agent|install|analyze|analysis|security|audit|test|math|calculate|equation|research)\b",
    re.IGNORECASE,
)


def pick_tier(user_prompt: str, forced_tier: str = "auto") -> str:
    """Cost-aware tier router ('light' vs 'heavy') using word-boundary detection."""
    if forced_tier in ("heavy", "light"):
        return forced_tier
    text = user_prompt.strip()
    if _HEAVY_RE.search(text) or len(text) > 140:
        return "heavy"
    if _LIGHT_RE.search(text) and len(text) <= 120:
        return "light"
    return "light" if len(text) <= 45 else "heavy"


TransportFn = Callable[..., LLMResponse]


class ModelRouter:
    """Zero-crash multi-provider & multi-model router with per-agent overrides."""

    def __init__(
        self,
        config: KaiserConfig,
        usage_tracker: UsageTracker | None = None,
        cache: ResponseCache | None = None,
        events: EventBus | None = None,
        transport: TransportFn | None = None,
    ) -> None:
        self.config = config
        self.usage = usage_tracker or UsageTracker(config.usage_file)
        self.cache = cache or ResponseCache(
            config.cache_file,
            max_entries=config.max_cache_entries,
            ttl_seconds=config.cache_ttl_seconds,
            enabled=config.enable_cache,
        )
        self.events = events or EventBus()
        self.discovery = ModelDiscovery(config)
        self._custom_transport = transport

        self._lock = threading.Lock()
        self.cooldowns: dict[tuple[str, str], float] = {}
        self.provider_cooldowns: dict[str, float] = {}
        self._auto_discovered: set[str] = set()

    def reset_state(self) -> None:
        with self._lock:
            self.cooldowns.clear()
            self.provider_cooldowns.clear()
            self._auto_discovered.clear()

    def _is_on_cooldown(self, provider_name: str, model_id: str) -> bool:
        with self._lock:
            return time.time() < self.cooldowns.get((provider_name, model_id), 0.0)

    def _is_provider_blocked(self, provider_name: str) -> bool:
        with self._lock:
            return time.time() < self.provider_cooldowns.get(provider_name, 0.0)

    def _set_cooldown(self, provider_name: str, model_id: str, seconds: int) -> None:
        with self._lock:
            self.cooldowns[(provider_name, model_id)] = time.time() + seconds

    def _set_provider_cooldown(self, provider_name: str, seconds: int) -> None:
        with self._lock:
            self.provider_cooldowns[provider_name] = time.time() + seconds

    def get_configured_providers(self) -> list[ProviderSpec]:
        active: list[ProviderSpec] = []
        for prov in self.config.providers:
            if not prov.requires_key or self.config.get_valid_api_key(prov.env_key):
                active.append(prov)
        return active

    def _parse_model_override(self, spec: str) -> tuple[str, str] | None:
        if "/" not in spec:
            return None
        provider_name, model_id = spec.split("/", 1)
        provider_name = provider_name.strip().lower()
        model_id = model_id.strip()
        if provider_name and model_id:
            return provider_name, model_id
        return None

    def _build_candidate_queue(
        self,
        configured: list[ProviderSpec],
        primary_tier: str,
        preferred_model: str = "",
    ) -> list[tuple[ProviderSpec, str, str]]:
        queue: list[tuple[ProviderSpec, str, str]] = []
        seen: set[tuple[str, str]] = set()

        if preferred_model:
            parsed = self._parse_model_override(preferred_model)
            if parsed:
                p_name, m_id = parsed
                for prov in configured:
                    if prov.name == p_name:
                        queue.append((prov, m_id, primary_tier))
                        seen.add((prov.name, m_id))
                        break

        secondary_tier = "light" if primary_tier == "heavy" else "heavy"
        for tier_name in (primary_tier, secondary_tier):
            for prov in configured:
                for mid in prov.models_for_tier(tier_name):
                    if not is_chat_model_id(prov.name, mid):
                        continue
                    key = (prov.name, mid)
                    if key not in seen:
                        seen.add(key)
                        queue.append((prov, mid, tier_name))
        return queue

    def _invoke_adapter(
        self,
        provider: ProviderSpec,
        api_key: str,
        model_id: str,
        messages: list[dict[str, Any]],
        tier: str,
        tools: list[dict[str, Any]] | None,
        temperature: float,
        max_tokens: int | None,
        mode: str,
        on_stream: StreamCallback | None,
    ) -> LLMResponse:
        if self._custom_transport is not None:
            return self._custom_transport(
                provider=provider,
                api_key=api_key,
                model_id=model_id,
                messages=messages,
                tier=tier,
                tools=tools,
                temperature=temperature,
                max_tokens=max_tokens,
                mode=mode,
                on_stream=on_stream,
            )

        timeout = self.config.request_timeout_seconds
        if provider.protocol == "anthropic":
            return call_anthropic(
                provider, api_key, model_id, messages, tier,
                temperature=temperature, max_tokens=max_tokens, timeout=timeout,
            )
        return call_openai_compat(
            provider, api_key, model_id, messages, tier,
            tools=tools, temperature=temperature, max_tokens=max_tokens,
            timeout=timeout, mode=mode, on_stream=on_stream,
        )

    def _call_with_retry(
        self,
        provider: ProviderSpec,
        api_key: str,
        model_id: str,
        messages: list[dict[str, Any]],
        tier: str,
        tools: list[dict[str, Any]] | None,
        temperature: float,
        max_tokens: int | None,
        mode: str,
        on_stream: StreamCallback | None,
        cancel_token: CancellationToken | None,
    ) -> LLMResponse:
        attempts = 2
        last_err: Exception | None = None
        for attempt in range(attempts):
            if cancel_token:
                cancel_token.raise_if_cancelled()
            try:
                return self._invoke_adapter(
                    provider, api_key, model_id, messages, tier,
                    tools, temperature, max_tokens, mode, on_stream,
                )
            except ProviderError as err:
                last_err = err
                if attempt == 0 and err.is_rate_limit and not err.is_daily_limit:
                    wait = self.config.retry_429_wait_seconds
                    self.events.log("429", f"{provider.name}/{model_id} rate-limited -> {wait}s retry...", level="warn")
                    time.sleep(wait)
                    continue
                raise
        raise last_err or ProviderError("Unknown LLM call failure", provider=provider.name, model=model_id)

    def chat(
        self,
        messages: list[dict[str, Any]],
        tier: str = "heavy",
        tools: list[dict[str, Any]] | None = None,
        json_fallback_messages: list[dict[str, Any]] | None = None,
        use_cache: bool = True,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        agent_name: str = "",
        preferred_model: str = "",
        on_stream: StreamCallback | None = None,
        cancel_token: CancellationToken | None = None,
    ) -> LLMResponse:
        """Send a chat request through the fallback queue with caching and retries."""
        if cancel_token:
            cancel_token.raise_if_cancelled()

        trimmed = trim_messages(messages, max_chars=self.config.context_max_chars)
        trimmed_fb = (
            trim_messages(json_fallback_messages, max_chars=self.config.context_max_chars)
            if json_fallback_messages
            else None
        )

        model_hint = preferred_model or self.config.agent_model_overrides.get(agent_name.lower(), "")
        cache_key = self.cache.make_key(tier, trimmed, bool(tools), temperature=temperature, model_hint=model_hint)
        if use_cache and on_stream is None:
            cached = self.cache.get(cache_key)
            if cached:
                self.events.log(
                    "CACHE",
                    f"Hit {cached.get('provider')}/{cached.get('model')} [0 quota]",
                    level="success",
                )
                return LLMResponse(
                    content=str(cached.get("content", "")),
                    tool_calls=list(cached.get("tool_calls") or []),
                    provider=str(cached.get("provider", "cache")),
                    model=str(cached.get("model", "cached")),
                    tier=str(cached.get("tier", tier)),
                    mode=str(cached.get("mode", "direct")),
                    cached=True,
                )

        configured = self.get_configured_providers()
        if not configured:
            raise RuntimeError(
                "No valid LLM API key configured. Run `/key` or add keys to `.env` (see `.env.example`)."
            )

        # Auto-discover for providers with empty model pools (e.g., NVIDIA, custom).
        if self._custom_transport is None:
            for prov in configured:
                if (
                    not prov.heavy_models
                    and not prov.light_models
                    and prov.name not in self._auto_discovered
                    and not self._is_provider_blocked(prov.name)
                ):
                    with self._lock:
                        self._auto_discovered.add(prov.name)
                    self.events.log("DISCOVER", f"Auto-fetching live models for {prov.name}...", level="info")
                    d_heavy, d_light = self.discovery.discover_provider(prov)
                    if d_heavy or d_light:
                        self.events.log("DISCOVER", f"{prov.name}: {len(d_heavy)}H / {len(d_light)}L ready", level="success")

        queue = self._build_candidate_queue(configured, primary_tier=tier, preferred_model=model_hint)
        if not queue:
            raise RuntimeError("No usable models found in configured providers. Try `/discover`.")

        non_blocked = [(p, m, t) for p, m, t in queue if not self._is_provider_blocked(p.name)]
        if non_blocked and all(self._is_on_cooldown(p.name, m) for p, m, _ in non_blocked):
            self.events.log("COOLDOWN", "All active models on cooldown — resetting cooldowns", level="warn")
            with self._lock:
                self.cooldowns.clear()

        errors: list[str] = []
        attempted: set[tuple[str, str]] = set()
        idx = 0

        while idx < len(queue):
            if cancel_token:
                cancel_token.raise_if_cancelled()
            prov, model_id, active_tier = queue[idx]
            idx += 1
            if (prov.name, model_id) in attempted:
                continue
            if self._is_on_cooldown(prov.name, model_id) or self._is_provider_blocked(prov.name):
                continue
            attempted.add((prov.name, model_id))

            api_key = self.config.get_valid_api_key(prov.env_key)
            if prov.requires_key and not api_key:
                continue

            mode = "native_tools" if tools else ("json_fallback" if trimmed_fb else "direct")
            if prov.protocol == "anthropic":
                effective_msgs = trimmed_fb or trimmed
                effective_tools = None
                mode = "json_fallback" if trimmed_fb else "direct"
            else:
                effective_msgs = trimmed
                effective_tools = tools

            badge = active_tier.upper() if active_tier == tier else f"{active_tier.upper()}-FB"
            self.events.log("MODEL", f"Trying {prov.name}/{model_id} [{badge}]", level="info")

            try:
                response = self._call_with_retry(
                    prov, api_key, model_id, effective_msgs, active_tier,
                    effective_tools, temperature, max_tokens, mode, on_stream, cancel_token,
                )
                self._record_success(cache_key, response, use_cache and on_stream is None, agent_name)
                return response

            except ProviderError as err:
                # Fallback to JSON tool mode when model rejects native tool calling.
                if effective_tools and trimmed_fb and err.is_tool_unsupported:
                    self.events.log("FALLBACK", f"{prov.name}/{model_id} tools unsupported -> JSON mode", level="warn")
                    try:
                        response = self._call_with_retry(
                            prov, api_key, model_id, trimmed_fb, active_tier,
                            None, temperature, max_tokens, "json_fallback", on_stream, cancel_token,
                        )
                        self._record_success(cache_key, response, use_cache and on_stream is None, agent_name)
                        return response
                    except ProviderError as fb_err:
                        err = fb_err

                # Gemini native REST fallback on connection drop (common on Termux).
                if (
                    prov.name == "gemini"
                    and err.is_connection_error
                    and self._custom_transport is None
                ):
                    self.events.log("NETFIX", "OpenAI endpoint drop -> Gemini native REST", level="warn")
                    try:
                        response = call_gemini_native(
                            prov, api_key, model_id, trimmed_fb or trimmed, active_tier,
                            temperature=temperature, max_tokens=max_tokens,
                            timeout=self.config.request_timeout_seconds,
                        )
                        self._record_success(cache_key, response, use_cache and on_stream is None, agent_name)
                        return response
                    except ProviderError as native_err:
                        err = native_err

                self.usage.record_error(prov.name)
                short = self.config.mask_secrets(str(err)).splitlines()[0][:120]

                if err.is_daily_limit:
                    self._set_provider_cooldown(prov.name, 3600)
                    self.events.log("SKIP", f"{prov.name} daily quota exhausted -> 1h cooldown", level="error")
                    errors.append(f"{prov.name}: daily quota ({short})")
                    continue

                if err.is_not_found and self._custom_transport is None and prov.name not in self._auto_discovered:
                    with self._lock:
                        self._auto_discovered.add(prov.name)
                    self.events.log("DISCOVER", f"{prov.name}/{model_id} 404 -> refreshing models", level="info")
                    new_h, new_l = self.discovery.discover_provider(prov)
                    disc = (new_h + new_l) if tier == "heavy" else (new_l + new_h)
                    inserted = 0
                    for d_mid in disc[:6]:
                        if (prov.name, d_mid) not in attempted:
                            d_tier = "heavy" if d_mid in new_h else "light"
                            queue.insert(idx + inserted, (prov, d_mid, d_tier))
                            inserted += 1

                cd = self.config.cooldown_seconds * (3 if err.is_not_found else 1)
                self._set_cooldown(prov.name, model_id, cd)
                self.events.log("SWITCH", f"{prov.name}/{model_id} failed ({short})", level="error")
                errors.append(short)

            except Exception as err:
                self.usage.record_error(prov.name)
                short = self.config.mask_secrets(f"{type(err).__name__}: {err}").splitlines()[0][:120]
                self._set_cooldown(prov.name, model_id, self.config.cooldown_seconds)
                self.events.log("SWITCH", f"{prov.name}/{model_id} error ({short})", level="error")
                errors.append(short)

        raise RuntimeError("All configured providers/models failed -> " + " | ".join(errors[-6:]))

    def _record_success(
        self,
        cache_key: str,
        response: LLMResponse,
        should_cache: bool,
        agent_name: str,
    ) -> None:
        self.usage.record(
            response.provider,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            elapsed_seconds=response.elapsed_seconds,
            model=response.model,
            agent_name=agent_name,
        )
        if should_cache:
            self.cache.set(cache_key, response.to_legacy_dict())
        self.events.log(
            "OK",
            f"{response.provider}/{response.model} ({response.usage.total_tokens} tok, {response.elapsed_seconds:.1f}s)",
            level="success",
        )
