"""Asynchronous background sending worker with spacing controls and graceful lifecycle."""
from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from .config import EmailOutreachSettings, get_email_settings
from .email_provider import BaseEmailProvider, DisabledEmailProvider
from .email_queue import process_one_queued_message, recover_stale_in_flight_messages
from .smtp_provider import SMTPProvider


def build_email_provider(settings: Optional[EmailOutreachSettings] = None) -> BaseEmailProvider:
    cfg = settings or get_email_settings()
    if cfg.email_provider == "smtp":
        return SMTPProvider(cfg)
    return DisabledEmailProvider(f"Unsupported email provider '{cfg.email_provider}'.")


class EmailOutreachWorker:
    """Thread-safe asynchronous worker draining the persistent SQLite email queue."""

    def __init__(
        self,
        db_path: Optional[str] = None,
        provider_factory: Optional[Callable[[], BaseEmailProvider]] = None,
        settings_factory: Optional[Callable[[], EmailOutreachSettings]] = None,
    ):
        self._db_path = db_path
        self._settings_factory = settings_factory or (lambda: get_email_settings(db_path=self._db_path))
        self._provider_factory = provider_factory or (lambda: build_email_provider(self._settings_factory()))
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._started_at: str = ""
        self._last_processed_at: str = ""
        self._total_processed: int = 0

    def is_running(self) -> bool:
        with self._lock:
            return bool(self._thread and self._thread.is_alive() and not self._stop_event.is_set())

    def start(self) -> bool:
        with self._lock:
            if self._thread and self._thread.is_alive():
                self._wake_event.set()
                return False
            cfg = self._settings_factory()
            recover_stale_in_flight_messages(db_path=cfg.db_path)
            self._stop_event.clear()
            self._wake_event.clear()
            self._started_at = datetime.now(timezone.utc).isoformat()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="DakiniEmailOutreachWorker",
                daemon=True,
            )
            self._thread.start()
            return True

    def stop(self, timeout: float = 5.0) -> bool:
        with self._lock:
            if not self._thread:
                return False
            self._stop_event.set()
            self._wake_event.set()
            thread = self._thread
        thread.join(timeout=timeout)
        with self._lock:
            self._thread = None
        return True

    def wake(self) -> None:
        self._wake_event.set()

    def process_pending_once(
        self,
        max_messages: int = 100,
        provider: Optional[BaseEmailProvider] = None,
    ) -> list[dict[str, Any]]:
        """Process currently due queued emails synchronously (useful for tests & manual drain)."""
        cfg = self._settings_factory()
        prov = provider or self._provider_factory()
        results: list[dict[str, Any]] = []
        for _ in range(max_messages):
            if self._stop_event.is_set():
                break
            res = process_one_queued_message(prov, settings=cfg, db_path=cfg.db_path)
            if not res.get("processed"):
                break
            results.append(res)
            with self._lock:
                self._total_processed += 1
                self._last_processed_at = datetime.now(timezone.utc).isoformat()
            if cfg.send_delay_seconds > 0:
                if self._stop_event.wait(timeout=cfg.send_delay_seconds):
                    break
        return results

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "is_running": bool(self._thread and self._thread.is_alive() and not self._stop_event.is_set()),
                "started_at": self._started_at,
                "last_processed_at": self._last_processed_at,
                "total_processed": self._total_processed,
            }

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            cfg = self._settings_factory()
            try:
                prov = self._provider_factory()
                res = process_one_queued_message(prov, settings=cfg, db_path=cfg.db_path)
            except Exception:
                res = {"processed": False}

            if res.get("processed"):
                with self._lock:
                    self._total_processed += 1
                    self._last_processed_at = datetime.now(timezone.utc).isoformat()
                if cfg.send_delay_seconds > 0:
                    self._stop_event.wait(timeout=cfg.send_delay_seconds)
                continue

            # No due message or daily limit reached: sleep until woken or poll interval elapses
            self._wake_event.wait(timeout=cfg.worker_poll_seconds)
            self._wake_event.clear()
