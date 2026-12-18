"""Email Provider Abstraction Layer."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Literal, Optional


@dataclass(frozen=True)
class OutboundEmailPayload:
    """Normalized payload handed to an email delivery provider."""

    email_id: str
    campaign_id: str
    to_email: str
    to_name: str
    from_email: str
    from_name: str
    reply_to: str
    subject: str
    body_text: str
    body_html: str = ""
    unsubscribe_url: str = ""
    idempotency_key: str = ""
    headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ProviderTestResult:
    connected: bool
    configured: bool
    provider: str
    message: str
    error: str = ""


@dataclass(frozen=True)
class ProviderSendResult:
    outcome: Literal["accepted", "transient_error", "permanent_error", "ambiguous"]
    provider: str
    message_id: str = ""
    smtp_code: int = 0
    response_text: str = ""
    error_message: str = ""
    smtp_stage: str = ""


class BaseEmailProvider(ABC):
    """Abstract interface for email sending providers."""

    provider_name: str = "base"

    @abstractmethod
    def is_configured(self) -> bool:
        """Return True when the provider has enough configuration to send."""

    @abstractmethod
    def test_connection(self, timeout_seconds: Optional[float] = None) -> ProviderTestResult:
        """Verify connectivity and authentication with the email provider."""

    @abstractmethod
    def send_email(self, payload: OutboundEmailPayload) -> ProviderSendResult:
        """Attempt to hand off one email to the provider and classify the outcome."""


class DisabledEmailProvider(BaseEmailProvider):
    """Safe no-op provider used when email credentials are not configured."""

    provider_name = "disabled"

    def __init__(self, reason: str = "Email provider credentials are not configured in environment variables."):
        self.reason = reason

    def is_configured(self) -> bool:
        return False

    def test_connection(self, timeout_seconds: Optional[float] = None) -> ProviderTestResult:
        return ProviderTestResult(
            connected=False,
            configured=False,
            provider=self.provider_name,
            message=self.reason,
            error="provider_not_configured",
        )

    def send_email(self, payload: OutboundEmailPayload) -> ProviderSendResult:
        return ProviderSendResult(
            outcome="permanent_error",
            provider=self.provider_name,
            error_message=self.reason,
            smtp_stage="configuration_check",
        )
