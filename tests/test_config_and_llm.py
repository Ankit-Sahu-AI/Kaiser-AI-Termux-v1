"""Unit tests for config, secret masking, LLM router, discovery, cache, context, and usage."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from kaiser.config import KaiserConfig, ProviderSpec, parse_env_file
from kaiser.core.cancellation import CancellationError, CancellationToken
from kaiser.llm.cache import ResponseCache
from kaiser.llm.context import compact_tool_output, trim_messages
from kaiser.llm.discovery import is_chat_model_id, split_heavy_light
from kaiser.llm.router import ModelRouter, pick_tier
from kaiser.llm.types import LLMResponse, ProviderError, TokenUsage
from kaiser.llm.usage import UsageTracker


def _make_cfg(tmp_path: Path) -> KaiserConfig:
    cfg = KaiserConfig(
        base_dir=tmp_path,
        env_file=tmp_path / ".env",
        workspace_dir=tmp_path / "workspace",
        logs_dir=tmp_path / "logs",
        data_dir=tmp_path / "data",
        memory_file=tmp_path / "kaiser_memory.md",
        db_file=tmp_path / "data" / "kaiser.db",
        session_file=tmp_path / "session.json",
        cache_file=tmp_path / "cache.json",
        usage_file=tmp_path / "usage.json",
        discovered_models_file=tmp_path / "discovered_models.json",
        run_log_file=tmp_path / "logs" / "kaiser_run.log",
        servers_file=tmp_path / "logs" / "servers.json",
        providers=[
            ProviderSpec(
                name="prov_a",
                base_url="https://a.example/v1",
                env_key="TEST_KEY_A",
                heavy_models=["model-a-heavy"],
                light_models=["model-a-light"],
            ),
            ProviderSpec(
                name="prov_b",
                base_url="https://b.example/v1",
                env_key="TEST_KEY_B",
                heavy_models=["model-b-heavy"],
                light_models=["model-b-light"],
            ),
        ],
    )
    cfg.ensure_dirs()
    return cfg


def test_parse_env_file_and_secret_scrubbing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_p = tmp_path / ".env"
    env_p.write_text(
        '# comment\nexport FOO="bar baz"\nGEMINI_API_KEY=AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz123456\n',
        encoding="utf-8",
    )
    parsed = parse_env_file(env_p)
    assert parsed["FOO"] == "bar baz"
    assert parsed["GEMINI_API_KEY"].startswith("AIza")

    cfg = _make_cfg(tmp_path)
    monkeypatch.setenv("TEST_KEY_A", "super_secret_token_987654")
    monkeypatch.setenv("CUSTOM_API_KEY", "sk-1234567890abcdef1234567890abcdef")
    masked = cfg.mask_secrets("key=super_secret_token_987654 other=sk-1234567890abcdef1234567890abcdef")
    assert "super_secret_token_987654" not in masked
    assert "sk-1234567890abcdef" not in masked

    scrubbed = cfg.scrubbed_subprocess_env()
    assert "TEST_KEY_A" not in scrubbed
    assert "CUSTOM_API_KEY" not in scrubbed
    assert "PATH" in scrubbed


def test_pick_tier_word_boundaries() -> None:
    # Regression check for v1 substring bugs ("hi" in "this", "ok" in "token", "app" in "happy")
    assert pick_tier("hi") == "light"
    assert pick_tier("build a happy python app") == "heavy"
    assert pick_tier("hello how are you") == "light"
    assert pick_tier("debug this token parser", forced_tier="auto") == "heavy"
    assert pick_tier("hi", forced_tier="heavy") == "heavy"
    assert pick_tier("build a server", forced_tier="light") == "light"


def test_discovery_filtering_and_size_split() -> None:
    assert is_chat_model_id("groq", "openai/gpt-oss-120b")
    assert not is_chat_model_id("groq", "canopylabs/orpheus-v1-english")
    assert not is_chat_model_id("gemini", "text-embedding-004")
    assert is_chat_model_id("openrouter", "openrouter/free")
    assert not is_chat_model_id("openrouter", "openai/gpt-4o")

    heavy, light = split_heavy_light(["openai/gpt-oss-120b", "openai/gpt-oss-20b", "llama-3.3-70b", "llama-3.1-8b-instant"])
    assert "openai/gpt-oss-120b" in heavy
    assert "llama-3.3-70b" in heavy
    assert "openai/gpt-oss-20b" in light
    assert "llama-3.1-8b-instant" in light


def test_response_cache_ttl(tmp_path: Path) -> None:
    cache = ResponseCache(tmp_path / "cache.json", ttl_seconds=1, enabled=True)
    key = cache.make_key("light", [{"role": "user", "content": "hi"}], False)
    cache.set(key, {"content": "hello", "provider": "p", "model": "m"})
    assert cache.get(key) is not None
    assert cache.stats()["hits"] == 1
    time.sleep(1.05)
    assert cache.get(key) is None


def test_context_trimming_and_compaction() -> None:
    huge = "A" * 5000 + "END_MARKER"
    compacted = compact_tool_output(huge, max_chars=500)
    assert len(compacted) <= 560
    assert "END_MARKER" in compacted
    assert "compacted" in compacted

    msgs = [{"role": "system", "content": "SYS"}]
    for i in range(20):
        msgs.append({"role": "user", "content": f"message {i} " + ("x" * 300)})
    trimmed = trim_messages(msgs, max_chars=2500, keep_recent=4)
    assert trimmed[0]["role"] == "system"
    assert len(trimmed) < len(msgs)
    assert "message 19" in trimmed[-1]["content"]


def test_router_fallback_on_failure_and_rate_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_KEY_A", "valid_key_a_123456")
    monkeypatch.setenv("TEST_KEY_B", "valid_key_b_123456")
    cfg = _make_cfg(tmp_path)
    cfg.retry_429_wait_seconds = 0
    calls: list[tuple[str, str]] = []

    def fake_transport(provider, model_id, **kwargs):
        calls.append((provider.name, model_id))
        if provider.name == "prov_a" and model_id == "model-a-heavy":
            raise ProviderError("HTTP 429 rate limited", provider="prov_a", model=model_id, status_code=429, is_rate_limit=True)
        return LLMResponse(
            content="Fallback succeeded!",
            provider=provider.name,
            model=model_id,
            tier=kwargs["tier"],
            mode="direct",
            usage=TokenUsage(input_tokens=10, output_tokens=5),
        )

    router = ModelRouter(cfg, transport=fake_transport)
    resp = router.chat([{"role": "user", "content": "hello"}], tier="heavy", use_cache=False)
    assert resp.content == "Fallback succeeded!"
    assert resp.provider == "prov_b"
    assert ("prov_a", "model-a-heavy") in calls
    # 429 retried once before switching
    assert calls.count(("prov_a", "model-a-heavy")) == 2
    assert router.usage.today_summary()["errors"] >= 1


def test_router_daily_limit_skips_whole_provider(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_KEY_A", "valid_key_a_123456")
    monkeypatch.setenv("TEST_KEY_B", "valid_key_b_123456")
    cfg = _make_cfg(tmp_path)
    calls: list[str] = []

    def fake_transport(provider, model_id, **kwargs):
        calls.append(f"{provider.name}/{model_id}")
        if provider.name == "prov_a":
            raise ProviderError("free-models-per-day quota exceeded", provider="prov_a", model=model_id, is_daily_limit=True)
        return LLMResponse(content="OK from B", provider=provider.name, model=model_id, tier="heavy")

    router = ModelRouter(cfg, transport=fake_transport)
    resp = router.chat([{"role": "user", "content": "test"}], tier="heavy", use_cache=False)
    assert resp.provider == "prov_b"
    # Second call should skip prov_a immediately!
    calls.clear()
    router.chat([{"role": "user", "content": "test 2"}], tier="heavy", use_cache=False)
    assert all(not c.startswith("prov_a/") for c in calls)


def test_router_respects_cancellation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_KEY_A", "valid_key_a_123456")
    cfg = _make_cfg(tmp_path)
    router = ModelRouter(cfg, transport=lambda **kw: LLMResponse(content="nope"))
    token = CancellationToken()
    token.cancel("user pressed Ctrl+C")
    with pytest.raises(CancellationError):
        router.chat([{"role": "user", "content": "hi"}], cancel_token=token)


def test_usage_tracker_migration_and_tokens(tmp_path: Path) -> None:
    usage_file = tmp_path / "usage.json"
    import datetime, json
    day = datetime.date.today().isoformat()
    usage_file.write_text(json.dumps({day: {"gemini": 3}}), encoding="utf-8")
    tracker = UsageTracker(usage_file)
    tracker.record("gemini", input_tokens=100, output_tokens=50, elapsed_seconds=1.2, model="gemini-2.5-flash", agent_name="coding")
    summary = tracker.format_summary()
    assert "4 req" in summary
    assert "150 tok" in summary
    assert "coding" in summary
