"""Usage tracker with daily requests, tokens, latency, errors, per-agent stats, and cost estimates."""

from __future__ import annotations

import datetime
import json
import threading
from pathlib import Path
from typing import Any

# Approximate USD per 1M tokens for cost awareness (free-tier providers default to $0).
ESTIMATED_RATES_PER_M: dict[str, tuple[float, float]] = {
    "gemini": (0.0, 0.0),
    "groq": (0.0, 0.0),
    "nvidia": (0.0, 0.0),
    "openrouter": (0.0, 0.0),
    "custom": (0.0, 0.0),
    "openai": (2.50, 10.00),
    "anthropic": (3.00, 15.00),
}


def estimate_cost_usd(provider: str, input_tokens: int, output_tokens: int, model: str = "") -> float:
    low_model = model.lower()
    if ":free" in low_model or low_model == "openrouter/free":
        return 0.0
    if "mini" in low_model or "haiku" in low_model or "flash" in low_model:
        if provider == "openai":
            return (input_tokens * 0.15 + output_tokens * 0.60) / 1_000_000
        if provider == "anthropic":
            return (input_tokens * 0.80 + output_tokens * 4.00) / 1_000_000
    in_rate, out_rate = ESTIMATED_RATES_PER_M.get(provider.lower(), (0.0, 0.0))
    return (input_tokens * in_rate + output_tokens * out_rate) / 1_000_000


class UsageTracker:
    """Thread-safe usage tracker compatible with v1 usage.json format."""

    def __init__(self, filepath: Path) -> None:
        self.filepath = filepath
        self._lock = threading.Lock()
        self.data: dict[str, Any] = self._load()

    def _today(self) -> str:
        return datetime.date.today().isoformat()

    def _load(self) -> dict[str, Any]:
        if not self.filepath.is_file():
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
            self.filepath.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.filepath.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
            tmp.replace(self.filepath)
        except OSError:
            pass

    def _day_bucket(self, day: str) -> dict[str, Any]:
        raw = self.data.get(day)
        if not isinstance(raw, dict):
            bucket: dict[str, Any] = {"providers": {}, "agents": {}, "errors": 0, "total_cost_usd": 0.0}
            self.data[day] = bucket
            return bucket
        # Migrate legacy v1 format: {provider: int_count}
        if "providers" not in raw:
            migrated_providers: dict[str, Any] = {}
            for k, v in raw.items():
                if isinstance(v, (int, float)):
                    migrated_providers[k] = {
                        "requests": int(v),
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "total_latency": 0.0,
                        "cost_usd": 0.0,
                    }
            bucket = {
                "providers": migrated_providers,
                "agents": {},
                "errors": 0,
                "total_cost_usd": 0.0,
            }
            self.data[day] = bucket
            return bucket
        return raw

    def record(
        self,
        provider_name: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        elapsed_seconds: float = 0.0,
        model: str = "",
        agent_name: str = "",
    ) -> None:
        with self._lock:
            day = self._today()
            bucket = self._day_bucket(day)
            providers = bucket.setdefault("providers", {})
            p_entry = providers.setdefault(
                provider_name,
                {"requests": 0, "input_tokens": 0, "output_tokens": 0, "total_latency": 0.0, "cost_usd": 0.0},
            )
            cost = estimate_cost_usd(provider_name, input_tokens, output_tokens, model=model)
            p_entry["requests"] = int(p_entry.get("requests", 0)) + 1
            p_entry["input_tokens"] = int(p_entry.get("input_tokens", 0)) + max(0, input_tokens)
            p_entry["output_tokens"] = int(p_entry.get("output_tokens", 0)) + max(0, output_tokens)
            p_entry["total_latency"] = round(float(p_entry.get("total_latency", 0.0)) + max(0.0, elapsed_seconds), 3)
            p_entry["cost_usd"] = round(float(p_entry.get("cost_usd", 0.0)) + cost, 6)
            bucket["total_cost_usd"] = round(float(bucket.get("total_cost_usd", 0.0)) + cost, 6)

            if agent_name:
                agents = bucket.setdefault("agents", {})
                a_entry = agents.setdefault(agent_name, {"requests": 0, "tokens": 0})
                a_entry["requests"] = int(a_entry.get("requests", 0)) + 1
                a_entry["tokens"] = int(a_entry.get("tokens", 0)) + max(0, input_tokens + output_tokens)

            self._save()

    def record_error(self, provider_name: str = "") -> None:
        with self._lock:
            day = self._today()
            bucket = self._day_bucket(day)
            bucket["errors"] = int(bucket.get("errors", 0)) + 1
            if provider_name:
                err_map = bucket.setdefault("provider_errors", {})
                err_map[provider_name] = int(err_map.get(provider_name, 0)) + 1
            self._save()

    def today_summary(self) -> dict[str, Any]:
        with self._lock:
            day = self._today()
            bucket = self._day_bucket(day) if day in self.data else {"providers": {}, "agents": {}, "errors": 0, "total_cost_usd": 0.0}
            return {
                "date": day,
                "providers": dict(bucket.get("providers", {})),
                "agents": dict(bucket.get("agents", {})),
                "errors": int(bucket.get("errors", 0)),
                "total_cost_usd": float(bucket.get("total_cost_usd", 0.0)),
            }

    def format_summary(self) -> str:
        summary = self.today_summary()
        lines = [f"📊 Kaiser AI Usage Summary ({summary['date']})"]
        providers = summary["providers"]
        if not providers:
            lines.append("  • No API calls recorded today yet.")
        else:
            total_req = 0
            total_in = 0
            total_out = 0
            for prov, stats in sorted(providers.items()):
                req = int(stats.get("requests", 0))
                tok_in = int(stats.get("input_tokens", 0))
                tok_out = int(stats.get("output_tokens", 0))
                lat = float(stats.get("total_latency", 0.0))
                avg = (lat / req) if req else 0.0
                total_req += req
                total_in += tok_in
                total_out += tok_out
                lines.append(
                    f"  • {prov:<12}: {req} req | {tok_in + tok_out} tok "
                    f"({tok_in} in / {tok_out} out) | avg {avg:.1f}s"
                )
            lines.append(
                f"  • TOTAL       : {total_req} req | {total_in + total_out} tok | "
                f"errors: {summary['errors']} | est. cost: ${summary['total_cost_usd']:.4f}"
            )
        agents = summary["agents"]
        if agents:
            lines.append("  By Specialist Agent:")
            for name, a_stats in sorted(agents.items()):
                lines.append(f"    - {name:<14}: {a_stats.get('requests', 0)} req ({a_stats.get('tokens', 0)} tok)")
        return "\n".join(lines)
