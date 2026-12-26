"""Thread-safe TTL response cache with atomic JSON persistence."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Any


class ResponseCache:
    """Caches identical LLM calls with TTL expiration to save free-tier quota."""

    def __init__(
        self,
        filepath: Path,
        max_entries: int = 300,
        ttl_seconds: int = 1800,
        enabled: bool = True,
    ) -> None:
        self.filepath = filepath
        self.max_entries = max(1, max_entries)
        self.ttl_seconds = max(0, ttl_seconds)
        self.enabled = enabled
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0
        self._store: dict[str, dict[str, Any]] = self._load()

    def _load(self) -> dict[str, dict[str, Any]]:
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
            if len(self._store) > self.max_entries:
                keys_to_keep = list(self._store.keys())[-self.max_entries :]
                self._store = {k: self._store[k] for k in keys_to_keep}
            tmp = self.filepath.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._store, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.filepath)
        except OSError:
            pass

    @staticmethod
    def make_key(
        tier: str,
        messages: list[dict[str, Any]],
        use_tools: bool,
        temperature: float = 0.2,
        model_hint: str = "",
    ) -> str:
        payload = json.dumps(
            {
                "tier": tier,
                "messages": messages,
                "use_tools": use_tools,
                "temperature": round(temperature, 3),
                "model_hint": model_hint,
            },
            sort_keys=True,
            ensure_ascii=False,
            default=str,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def get(self, key: str) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        now = time.time()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                self.misses += 1
                return None
            # Support legacy cache entries without wrapped metadata.
            if "value" in entry and "ts" in entry:
                if self.ttl_seconds > 0 and (now - float(entry["ts"])) > self.ttl_seconds:
                    del self._store[key]
                    self.misses += 1
                    return None
                self.hits += 1
                return dict(entry["value"])
            self.hits += 1
            return dict(entry)

    def set(self, key: str, value: dict[str, Any]) -> None:
        if not self.enabled:
            return
        with self._lock:
            self._store[key] = {"ts": time.time(), "value": value}
            self._save()

    def clear(self) -> None:
        with self._lock:
            self._store.clear()
            self.hits = 0
            self.misses = 0
            self._save()

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "entries": len(self._store),
                "hits": self.hits,
                "misses": self.misses,
                "ttl_seconds": self.ttl_seconds,
            }
