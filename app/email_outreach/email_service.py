"""High-level Email Outreach Service facade coordinating provider, campaigns, and async worker."""
from __future__ import annotations

from typing import Any, Callable, Optional

from app.config import DATABASE_PATH

from .config import EmailOutreachSettings, get_email_settings
from .email_campaign import cancel_email_campaign, pause_email_campaign, resume_email_campaign
from .email_provider import BaseEmailProvider
from .email_queue import enqueue_approved_messages
from .email_scheduler import EmailOutreachWorker, build_email_provider


class EmailOutreachService:
    """Facade wrapping EmailOutreachSettings, provider, and durable async sending worker."""

    def __init__(
        self,
        db_path: Optional[str] = None,
        provider_override: Optional[BaseEmailProvider] = None,
        settings_factory: Optional[Callable[[], EmailOutreachSettings]] = None,
    ):
        self.db_path = db_path or DATABASE_PATH
        self._settings_factory = settings_factory or (lambda: get_email_settings(db_path=self.db_path))
        self._provider_override = provider_override
        self.worker = EmailOutreachWorker(
            db_path=self.db_path,
            provider_factory=self.get_provider,
            settings_factory=self.get_settings,
        )

    def get_settings(self) -> EmailOutreachSettings:
        return self._settings_factory()

    def get_provider(self) -> BaseEmailProvider:
        if self._provider_override is not None:
            return self._provider_override
        return build_email_provider(self.get_settings())

    def ensure_worker_running_and_wake(self) -> None:
        if not self.worker.is_running():
            self.worker.start()
        else:
            self.worker.wake()

    def start_campaign_sending(
        self,
        campaign_id: str,
        *,
        email_ids: Optional[list[str]] = None,
        process_async: bool = True,
    ) -> dict[str, Any]:
        """Validate provider readiness, enqueue approved messages, and trigger delivery."""
        provider = self.get_provider()
        if not provider.is_configured():
            raise RuntimeError(
                "Email provider is not configured. Set SMTP_HOST, SMTP_USERNAME, SMTP_PASSWORD, "
                "and EMAIL_FROM_ADDRESS in environment variables before sending."
            )

        enqueue_res = enqueue_approved_messages(
            campaign_id=campaign_id,
            email_ids=email_ids,
            db_path=self.db_path,
        )
        processed_sync: list[dict[str, Any]] = []
        if enqueue_res["queued_count"] > 0:
            if process_async:
                self.ensure_worker_running_and_wake()
            else:
                processed_sync = self.worker.process_pending_once(
                    max_messages=max(10, enqueue_res["queued_count"]),
                    provider=provider,
                )

        return {
            **enqueue_res,
            "async_mode": process_async,
            "worker_status": self.worker.get_status(),
            "processed_sync": processed_sync,
        }

    def pause_campaign(self, campaign_id: str) -> dict[str, Any]:
        return pause_email_campaign(campaign_id, db_path=self.db_path)

    def resume_campaign(self, campaign_id: str) -> dict[str, Any]:
        res = resume_email_campaign(campaign_id, db_path=self.db_path)
        if res.get("status") in ("queued", "sending"):
            self.ensure_worker_running_and_wake()
        return res

    def cancel_campaign(self, campaign_id: str) -> dict[str, Any]:
        return cancel_email_campaign(campaign_id, db_path=self.db_path)


_SERVICE_SINGLETON: Optional[EmailOutreachService] = None


def get_email_service(db_path: Optional[str] = None) -> EmailOutreachService:
    global _SERVICE_SINGLETON
    if _SERVICE_SINGLETON is None or (db_path and _SERVICE_SINGLETON.db_path != db_path):
        _SERVICE_SINGLETON = EmailOutreachService(db_path=db_path or DATABASE_PATH)
    return _SERVICE_SINGLETON
