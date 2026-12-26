"""Structured rotating file logger with automatic secret redaction."""

from __future__ import annotations

import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable


class _SecretMaskingFilter(logging.Filter):
    def __init__(self, masker: Callable[[str], str]) -> None:
        super().__init__()
        self._masker = masker

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            record.msg = self._masker(rendered)
            record.args = ()
        except Exception:
            pass
        return True


class _JsonLineFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        event = getattr(record, "event", None)
        if event:
            payload["event"] = event
        meta = getattr(record, "meta", None)
        if isinstance(meta, dict):
            payload["meta"] = meta
        return json.dumps(payload, ensure_ascii=False)


def setup_logging(
    log_file: Path,
    masker: Callable[[str], str] | None = None,
    level: int = logging.INFO,
    max_bytes: int = 2 * 1024 * 1024,
    backup_count: int = 3,
) -> logging.Logger:
    """Configure the `kaiser` logger with rotating structured JSONL logs."""
    logger = logging.getLogger("kaiser")
    logger.setLevel(level)
    logger.propagate = False

    # Avoid duplicate handlers across re-initialization.
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass

    try:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            log_file,
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
        handler.setFormatter(_JsonLineFormatter())
        if masker is not None:
            handler.addFilter(_SecretMaskingFilter(masker))
        logger.addHandler(handler)
    except OSError:
        logger.addHandler(logging.NullHandler())

    return logger
