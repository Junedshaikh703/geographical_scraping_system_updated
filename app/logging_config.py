"""Centralized structured execution logging with automatic secret redaction and request tracing.

Provides:
- Human-readable console logs for live terminal observation.
- Rotating JSONL execution log file at ``data/logs/dakini_execution.jsonl``.
- Thread-safe in-memory ring buffer exposed via ``get_recent_execution_logs()`` for ``GET /api/logs/recent``.
- Request correlation via ``request_id_var`` (``X-Request-ID``).
- Automatic redaction of API keys (``AQ.*``, ``AIza*``, ``sk-*``, Bearer tokens).
"""
from __future__ import annotations

from collections import deque
from contextvars import ContextVar
from datetime import datetime, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re
import threading
from typing import Any

from app.config import DATA_DIR

request_id_var: ContextVar[str] = ContextVar("dakini_request_id", default="-")

LOG_DIR = Path(DATA_DIR) / "logs"
EXECUTION_LOG_FILE = LOG_DIR / "dakini_execution.jsonl"

_SECRET_PATTERNS = [
    re.compile(r"AQ\.[A-Za-z0-9._-]{8,}"),
    re.compile(r"AIza[A-Za-z0-9._-]{12,}"),
    re.compile(r"sk-[A-Za-z0-9._-]{12,}"),
    re.compile(r"(Bearer\s+)[A-Za-z0-9._-]{12,}", re.I),
]

_RING_LOCK = threading.Lock()
_RECENT_LOGS: deque[dict[str, Any]] = deque(maxlen=500)
_CONFIGURED = False
_CONFIG_LOCK = threading.Lock()


def redact_secrets(text: str) -> str:
    """Mask API keys and bearer tokens so secrets never appear in logs."""
    if not text:
        return ""
    cleaned = str(text)
    for pat in _SECRET_PATTERNS:
        if pat.groups:
            cleaned = pat.sub(r"\1[REDACTED]", cleaned)
        else:
            cleaned = pat.sub("[REDACTED]", cleaned)
    return cleaned


def _sanitize_value(val: Any) -> Any:
    if isinstance(val, str):
        return redact_secrets(val)
    if isinstance(val, dict):
        out: dict[str, Any] = {}
        for k, v in val.items():
            kl = str(k).lower()
            if any(s in kl for s in ("api_key", "apikey", "password", "secret", "token")) and "tokens" not in kl:
                out[k] = "[REDACTED]"
            else:
                out[k] = _sanitize_value(v)
        return out
    if isinstance(val, (list, tuple)):
        return [_sanitize_value(x) for x in val]
    return val


def _record_to_entry(record: logging.LogRecord) -> dict[str, Any]:
    msg = redact_secrets(record.getMessage())
    event = getattr(record, "exec_event", None) or "LOG"
    details = getattr(record, "exec_details", None)
    safe_details = _sanitize_value(details) if isinstance(details, dict) else {}
    req_id = getattr(record, "request_id", None) or request_id_var.get("-")
    return {
        "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
        "level": record.levelname,
        "logger": record.name,
        "request_id": req_id,
        "event": event,
        "message": msg,
        "details": safe_details,
    }


class _ConsoleExecutionFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = _record_to_entry(record)
        ts = entry["timestamp"][:19].replace("T", " ")
        detail_str = ""
        if entry["details"]:
            pairs = [f"{k}={v}" for k, v in entry["details"].items() if v not in (None, "", [], {})]
            if pairs:
                detail_str = " | " + ", ".join(pairs)
        return (
            f"[{ts} UTC] [{entry['level']}] [req={entry['request_id']}] "
            f"[{entry['logger']}] [{entry['event']}] {entry['message']}{detail_str}"
        )


class _JsonlExecutionFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps(_record_to_entry(record), ensure_ascii=False, default=str)


class _RingBufferHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            entry = _record_to_entry(record)
            with _RING_LOCK:
                _RECENT_LOGS.append(entry)
        except Exception:
            pass


def configure_execution_logging(level: int = logging.INFO) -> Path:
    """Configure console, rotating JSONL file, and in-memory handlers for the ``dakini`` logger tree."""
    global _CONFIGURED
    with _CONFIG_LOCK:
        dakini_logger = logging.getLogger("dakini")
        dakini_logger.setLevel(level)
        if _CONFIGURED and dakini_logger.handlers:
            return EXECUTION_LOG_FILE

        LOG_DIR.mkdir(parents=True, exist_ok=True)

        # Avoid duplicate handlers across reloads
        dakini_logger.handlers.clear()
        dakini_logger.propagate = True

        console_handler = logging.StreamHandler()
        console_handler.setLevel(level)
        console_handler.setFormatter(_ConsoleExecutionFormatter())
        dakini_logger.addHandler(console_handler)

        try:
            file_handler = RotatingFileHandler(
                str(EXECUTION_LOG_FILE),
                maxBytes=5 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            file_handler.setLevel(level)
            file_handler.setFormatter(_JsonlExecutionFormatter())
            dakini_logger.addHandler(file_handler)
        except Exception:
            pass

        ring_handler = _RingBufferHandler()
        ring_handler.setLevel(level)
        dakini_logger.addHandler(ring_handler)

        _CONFIGURED = True
        return EXECUTION_LOG_FILE


def log_execution(
    logger: logging.Logger,
    event: str,
    message: str,
    *,
    level: int = logging.INFO,
    **details: Any,
) -> None:
    """Emit a structured execution event with automatic secret redaction and request correlation."""
    if not _CONFIGURED:
        configure_execution_logging()
    logger.log(
        level,
        redact_secrets(message),
        extra={
            "exec_event": event,
            "exec_details": _sanitize_value(details),
            "request_id": request_id_var.get("-"),
        },
    )


def get_recent_execution_logs(
    *,
    limit: int = 100,
    logger_prefix: str = "",
    level: str = "",
    event: str = "",
) -> list[dict[str, Any]]:
    """Return recent execution log entries (newest first) from the in-memory ring buffer."""
    with _RING_LOCK:
        items = list(_RECENT_LOGS)

    if logger_prefix:
        lp = logger_prefix.strip().lower()
        items = [x for x in items if x["logger"].lower().startswith(lp)]
    if level:
        lv = level.strip().upper()
        items = [x for x in items if x["level"] == lv]
    if event:
        ev = event.strip().upper()
        items = [x for x in items if ev in x["event"].upper()]

    items.reverse()
    return items[: max(1, min(500, int(limit)))]


def clear_recent_execution_logs() -> None:
    """Clear in-memory recent logs (helper for isolated unit tests)."""
    with _RING_LOCK:
        _RECENT_LOGS.clear()
