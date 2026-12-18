"""
usage.py — Daily API usage tracker (provider ke hisaab se request count).
Data local `usage.json` me save hota hai.
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any

from config import USAGE_FILE


class UsageTracker:
    def __init__(self, filepath: Path = USAGE_FILE) -> None:
        self.filepath = filepath
        self.data: dict[str, dict[str, int]] = self._load()

    def _today(self) -> str:
        return datetime.date.today().isoformat()

    def _load(self) -> dict[str, dict[str, int]]:
        if not self.filepath.exists():
            return {}
        try:
            raw: Any = json.loads(self.filepath.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
        except (OSError, json.JSONDecodeError):
            pass
        return {}

    def _save(self) -> None:
        try:
            self.filepath.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        except OSError:
            pass

    def record(self, provider_name: str) -> None:
        day = self._today()
        if day not in self.data or not isinstance(self.data[day], dict):
            self.data[day] = {}
        self.data[day][provider_name] = int(self.data[day].get(provider_name, 0)) + 1
        self._save()

    def format_summary(self) -> str:
        day = self._today()
        today_stats = self.data.get(day, {})

        lines = [f"📊 Kaiser AI Usage Summary ({day})"]
        if not today_stats:
            lines.append("  • Aaj abhi tak koi API call nahi hui hai.")
        else:
            total = 0
            for prov, count in sorted(today_stats.items()):
                lines.append(f"  • {prov:<12}: {count} requests")
                total += int(count)
            lines.append(f"  • TOTAL       : {total} requests")
        return "\n".join(lines)
