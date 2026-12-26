"""Provider-independent LLM adapters (OpenAI-compat, Gemini native REST, Anthropic)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any

from kaiser.config import ProviderSpec
from kaiser.llm.context import estimate_tokens
from kaiser.llm.types import LLMResponse, ProviderError, StreamCallback, TokenUsage

DAILY_LIMIT_MARKERS: tuple[str, ...] = (
    "free-models-per-day",
    "requests per day",
    "daily limit",
    "daily quota",
    "per-day",
    "insufficient_quota",
    "exceeded your current quota",
)

TOOL_UNSUPPORTED_MARKERS: tuple[str, ...] = (
    "tool",
    "function",
    "not support",
    "unsupported",
    "not enabled",
    "does not support",
)


def classify_http_error(
    provider_name: str,
    model_id: str,
    status_code: int | None,
    body_text: str,
    is_connection: bool = False,
) -> ProviderError:
    low = body_text.lower()
    is_daily = any(m in low for m in DAILY_LIMIT_MARKERS)
    is_rate = status_code == 429 or "rate limit" in low or "rate_limit" in low
    is_404 = status_code == 404 or "does not exist" in low or "unavailable for free" in low
    is_tool_err = status_code in (400, 404, 422) and any(m in low for m in TOOL_UNSUPPORTED_MARKERS)
    snippet = body_text.replace("\n", " ").strip()[:200]
    prefix = f"{provider_name}/{model_id}"
    msg = f"{prefix} HTTP {status_code}: {snippet}" if status_code else f"{prefix}: {snippet}"
    return ProviderError(
        message=msg,
        provider=provider_name,
        model=model_id,
        status_code=status_code,
        retryable=not is_daily and status_code not in (401, 403),
        is_rate_limit=is_rate,
        is_daily_limit=is_daily,
        is_not_found=is_404,
        is_tool_unsupported=is_tool_err,
        is_connection_error=is_connection,
    )


def _extract_text(raw_content: Any) -> str:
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


def _parse_openai_json(
    data: dict[str, Any],
    provider_name: str,
    model_id: str,
    tier: str,
    mode: str,
    elapsed: float,
    prompt_messages: list[dict[str, Any]],
) -> LLMResponse:
    choices = data.get("choices") or []
    if not choices:
        raise ProviderError("Empty choices in API response", provider=provider_name, model=model_id)

    choice = choices[0]
    msg = choice.get("message") or {}
    content = _extract_text(msg.get("content"))

    tool_calls: list[dict[str, Any]] = []
    for idx, tc in enumerate(msg.get("tool_calls") or []):
        fn = tc.get("function") or {}
        raw_args = fn.get("arguments", "{}")
        if not isinstance(raw_args, str):
            raw_args = json.dumps(raw_args)
        tool_calls.append(
            {
                "id": tc.get("id") or f"call_{idx}",
                "type": "function",
                "function": {
                    "name": str(fn.get("name", "")),
                    "arguments": raw_args or "{}",
                },
            }
        )

    raw_usage = data.get("usage") or {}
    in_tok = int(raw_usage.get("prompt_tokens") or estimate_tokens(prompt_messages))
    out_tok = int(raw_usage.get("completion_tokens") or estimate_tokens(content or tool_calls))

    return LLMResponse(
        content=content,
        tool_calls=tool_calls,
        provider=provider_name,
        model=model_id,
        tier=tier,
        mode=mode,
        usage=TokenUsage(input_tokens=in_tok, output_tokens=out_tok),
        elapsed_seconds=elapsed,
        finish_reason=str(choice.get("finish_reason") or ""),
    )


def _post_json_urllib(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout: int,
    provider_name: str,
    model_id: str,
) -> dict[str, Any]:
    encoded = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=encoded, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8", errors="replace") if err.fp else str(err)
        raise classify_http_error(provider_name, model_id, int(err.code), body) from err
    except (urllib.error.URLError, TimeoutError, OSError) as err:
        raise classify_http_error(provider_name, model_id, None, str(err), is_connection=True) from err
    except json.JSONDecodeError as err:
        raise ProviderError(
            f"{provider_name}/{model_id}: Invalid JSON response ({err})",
            provider=provider_name,
            model=model_id,
        ) from err


def _stream_openai_urllib(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout: int,
    provider_name: str,
    model_id: str,
    tier: str,
    mode: str,
    on_stream: StreamCallback,
    prompt_messages: list[dict[str, Any]],
) -> LLMResponse:
    t0 = time.monotonic()
    stream_payload = dict(payload)
    stream_payload["stream"] = True
    encoded = json.dumps(stream_payload).encode("utf-8")
    req = urllib.request.Request(url, data=encoded, headers=headers, method="POST")

    content_parts: list[str] = []
    tool_chunks: dict[int, dict[str, Any]] = {}
    finish_reason = ""

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                choice = choices[0]
                if choice.get("finish_reason"):
                    finish_reason = str(choice["finish_reason"])
                delta = choice.get("delta") or {}
                text_piece = delta.get("content")
                if text_piece:
                    content_parts.append(text_piece)
                    on_stream(text_piece)
                for tc in delta.get("tool_calls") or []:
                    idx = int(tc.get("index", 0))
                    entry = tool_chunks.setdefault(
                        idx, {"id": tc.get("id") or f"call_{idx}", "type": "function", "function": {"name": "", "arguments": ""}}
                    )
                    if tc.get("id"):
                        entry["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        entry["function"]["name"] += str(fn["name"])
                    if fn.get("arguments"):
                        entry["function"]["arguments"] += str(fn["arguments"])
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8", errors="replace") if err.fp else str(err)
        raise classify_http_error(provider_name, model_id, int(err.code), body) from err
    except (urllib.error.URLError, TimeoutError, OSError) as err:
        raise classify_http_error(provider_name, model_id, None, str(err), is_connection=True) from err

    content = "".join(content_parts).strip()
    tool_calls = [tool_chunks[k] for k in sorted(tool_chunks)]
    return LLMResponse(
        content=content,
        tool_calls=tool_calls,
        provider=provider_name,
        model=model_id,
        tier=tier,
        mode=mode,
        usage=TokenUsage(
            input_tokens=estimate_tokens(prompt_messages),
            output_tokens=estimate_tokens(content or tool_calls),
        ),
        elapsed_seconds=time.monotonic() - t0,
        finish_reason=finish_reason,
    )


def call_openai_compat(
    provider: ProviderSpec,
    api_key: str,
    model_id: str,
    messages: list[dict[str, Any]],
    tier: str,
    tools: list[dict[str, Any]] | None = None,
    temperature: float = 0.2,
    max_tokens: int | None = None,
    timeout: int = 40,
    mode: str = "native_tools",
    on_stream: StreamCallback | None = None,
) -> LLMResponse:
    """Call any OpenAI-compatible chat completions endpoint using pure stdlib urllib."""
    url = provider.base_url.rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json", **provider.extra_headers}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload: dict[str, Any] = {
        "model": model_id,
        "messages": messages,
        "temperature": temperature,
    }
    if max_tokens and max_tokens > 0:
        payload["max_tokens"] = max_tokens
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    if on_stream is not None and not tools:
        return _stream_openai_urllib(
            url, headers, payload, timeout, provider.name, model_id, tier, mode, on_stream, messages
        )

    t0 = time.monotonic()
    data = _post_json_urllib(url, headers, payload, timeout, provider.name, model_id)
    return _parse_openai_json(data, provider.name, model_id, tier, mode, time.monotonic() - t0, messages)


def call_gemini_native(
    provider: ProviderSpec,
    api_key: str,
    model_id: str,
    messages: list[dict[str, Any]],
    tier: str,
    temperature: float = 0.25,
    max_tokens: int | None = None,
    timeout: int = 40,
) -> LLMResponse:
    """Fallback adapter using Gemini native v1beta generateContent REST API."""
    native_base = provider.native_base_url or "https://generativelanguage.googleapis.com/v1beta"
    url = f"{native_base.rstrip('/')}/models/{model_id}:generateContent"

    sys_text = ""
    contents: list[dict[str, Any]] = []
    for msg in messages:
        role = msg.get("role", "user")
        text = str(msg.get("content") or "").strip()
        if not text:
            continue
        if role == "system":
            sys_text = f"{sys_text}\n{text}".strip()
            continue
        g_role = "model" if role == "assistant" else "user"
        if contents and contents[-1]["role"] == g_role:
            contents[-1]["parts"][0]["text"] += "\n\n" + text
        else:
            contents.append({"role": g_role, "parts": [{"text": text}]})

    if not contents:
        contents = [{"role": "user", "parts": [{"text": "Hello"}]}]

    gen_cfg: dict[str, Any] = {"temperature": temperature}
    if max_tokens and max_tokens > 0:
        gen_cfg["maxOutputTokens"] = max_tokens

    payload: dict[str, Any] = {"contents": contents, "generationConfig": gen_cfg}
    if model_id.startswith("gemma-") and sys_text:
        contents[0]["parts"][0]["text"] = f"[SYSTEM]\n{sys_text}\n\n[USER]\n" + contents[0]["parts"][0]["text"]
    elif sys_text:
        payload["system_instruction"] = {"parts": [{"text": sys_text}]}

    headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}
    t0 = time.monotonic()
    data = _post_json_urllib(url, headers, payload, timeout, "gemini", model_id)
    elapsed = time.monotonic() - t0

    candidates = data.get("candidates") or []
    if not candidates:
        raise ProviderError("Gemini native response had empty candidates", provider="gemini", model=model_id)
    parts = (candidates[0].get("content") or {}).get("parts") or []
    reply_text = "".join(str(p.get("text", "")) for p in parts).strip()
    if not reply_text:
        raise ProviderError("Gemini native returned empty text", provider="gemini", model=model_id)

    usage_meta = data.get("usageMetadata") or {}
    in_tok = int(usage_meta.get("promptTokenCount") or estimate_tokens(messages))
    out_tok = int(usage_meta.get("candidatesTokenCount") or estimate_tokens(reply_text))

    return LLMResponse(
        content=reply_text,
        tool_calls=[],
        provider="gemini",
        model=model_id,
        tier=tier,
        mode="json_fallback",
        usage=TokenUsage(input_tokens=in_tok, output_tokens=out_tok),
        elapsed_seconds=elapsed,
    )


def call_anthropic(
    provider: ProviderSpec,
    api_key: str,
    model_id: str,
    messages: list[dict[str, Any]],
    tier: str,
    temperature: float = 0.2,
    max_tokens: int | None = None,
    timeout: int = 40,
) -> LLMResponse:
    """Adapter for Anthropic Messages API (pure stdlib urllib)."""
    url = provider.base_url.rstrip("/") + "/messages"
    sys_parts: list[str] = []
    anth_msgs: list[dict[str, Any]] = []
    for m in messages:
        role = m.get("role", "user")
        content = str(m.get("content") or "").strip()
        if not content:
            continue
        if role == "system":
            sys_parts.append(content)
            continue
        mapped_role = "assistant" if role == "assistant" else "user"
        if anth_msgs and anth_msgs[-1]["role"] == mapped_role:
            anth_msgs[-1]["content"] += "\n\n" + content
        else:
            anth_msgs.append({"role": mapped_role, "content": content})

    if not anth_msgs:
        anth_msgs = [{"role": "user", "content": "Hello"}]

    payload: dict[str, Any] = {
        "model": model_id,
        "max_tokens": max_tokens or 2048,
        "temperature": temperature,
        "messages": anth_msgs,
    }
    if sys_parts:
        payload["system"] = "\n\n".join(sys_parts)

    headers = {
        "Content-Type": "application/json",
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }
    t0 = time.monotonic()
    data = _post_json_urllib(url, headers, payload, timeout, "anthropic", model_id)
    elapsed = time.monotonic() - t0

    blocks = data.get("content") or []
    text = "\n".join(str(b.get("text", "")) for b in blocks if isinstance(b, dict) and b.get("type") == "text").strip()
    usage = data.get("usage") or {}
    return LLMResponse(
        content=text,
        tool_calls=[],
        provider="anthropic",
        model=model_id,
        tier=tier,
        mode="json_fallback",
        usage=TokenUsage(
            input_tokens=int(usage.get("input_tokens") or estimate_tokens(messages)),
            output_tokens=int(usage.get("output_tokens") or estimate_tokens(text)),
        ),
        elapsed_seconds=elapsed,
        finish_reason=str(data.get("stop_reason") or ""),
    )
