"""Email Outreach configuration loaded exclusively from environment variables.

Provider secrets (SMTP username/password, API tokens) are never stored in SQLite,
returned by API responses, or logged.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from app.config import DATABASE_PATH


def _bool_env(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int_env(name: str, default: int, minimum: int = 0) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default


def _float_env(name: str, default: float, minimum: float = 0.0) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, float(raw))
    except ValueError:
        return default


@dataclass(frozen=True)
class EmailOutreachSettings:
    """Resolved email outreach and SMTP provider configuration."""

    db_path: str
    email_provider: str
    smtp_host: str
    smtp_port: int
    smtp_security: str  # starttls | ssl | none
    smtp_username: str
    smtp_password: str
    smtp_timeout_seconds: float
    from_address: str
    from_name: str
    daily_limit: int
    send_delay_seconds: float
    max_retries: int
    retry_base_seconds: float
    cooldown_days: int
    public_base_url: str
    outreach_api_key: str
    allow_local_unauth: bool
    llm_provider: str  # auto | none | gemini | anthropic | openai
    llm_model: str
    worker_poll_seconds: float
    default_approval_mode: str

    @property
    def is_smtp_configured(self) -> bool:
        """Return True when minimum required SMTP credentials/host are present."""
        if not self.smtp_host or not self.from_address:
            return False
        # Require credentials for authenticated relays (or allow unauthenticated local test relays on localhost when security='none')
        is_local_relay = self.smtp_host.lower() in {"localhost", "127.0.0.1", "::1"}
        if self.smtp_security == "none" and is_local_relay and not self.smtp_username and not self.smtp_password:
            return True
        return bool(self.smtp_username and self.smtp_password)

    @property
    def sending_enabled(self) -> bool:
        """Sending is disabled unless the configured provider has valid credentials."""
        if self.email_provider == "smtp":
            return self.is_smtp_configured
        return False

    def public_summary(self) -> dict[str, object]:
        """Return non-sensitive configuration status safe for API responses and UI display."""
        return {
            "provider": self.email_provider,
            "configured": self.is_smtp_configured,
            "sending_enabled": self.sending_enabled,
            "smtp_host": self.smtp_host,
            "smtp_port": self.smtp_port,
            "smtp_security": self.smtp_security,
            "username_configured": bool(self.smtp_username),
            "password_configured": bool(self.smtp_password),
            "sender_email": self.from_address,
            "sender_display_name": self.from_name,
            "daily_limit": self.daily_limit,
            "send_delay_seconds": self.send_delay_seconds,
            "max_retries": self.max_retries,
            "cooldown_days": self.cooldown_days,
            "default_approval_mode": self.default_approval_mode,
            "llm_provider": self.llm_provider,
            "auth_required": True,
            "api_key_configured": bool(self.outreach_api_key),
            "allow_local_unauth": self.allow_local_unauth and not bool(self.outreach_api_key),
            "public_base_url": self.public_base_url,
        }


def get_email_settings(db_path: str | None = None) -> EmailOutreachSettings:
    """Read live email outreach configuration from environment variables."""
    smtp_host = os.getenv("SMTP_HOST", "").strip()
    smtp_security = os.getenv("SMTP_SECURITY", "starttls").strip().lower() or "starttls"
    if smtp_security not in {"starttls", "ssl", "none"}:
        smtp_security = "starttls"
    default_port = 465 if smtp_security == "ssl" else (25 if smtp_security == "none" else 587)
    smtp_port = _int_env("SMTP_PORT", default_port, minimum=1)
    smtp_user = os.getenv("SMTP_USERNAME", "").strip()
    smtp_pass = os.getenv("SMTP_PASSWORD", "")
    from_addr = os.getenv("EMAIL_FROM_ADDRESS", "").strip() or smtp_user
    from_name = os.getenv("EMAIL_FROM_NAME", "").strip()

    raw_llm = os.getenv("EMAIL_LLM_PROVIDER", "").strip().lower()
    if not raw_llm:
        raw_llm = os.getenv("CDE_LLM_PROVIDER", "auto").strip().lower() or "auto"

    approval_mode = os.getenv("EMAIL_DEFAULT_APPROVAL_MODE", "manual").strip().lower()
    if approval_mode not in {"manual", "automatic"}:
        approval_mode = "manual"

    return EmailOutreachSettings(
        db_path=db_path or os.getenv("DATABASE_PATH", DATABASE_PATH),
        email_provider=os.getenv("EMAIL_PROVIDER", "smtp").strip().lower() or "smtp",
        smtp_host=smtp_host,
        smtp_port=smtp_port,
        smtp_security=smtp_security,
        smtp_username=smtp_user,
        smtp_password=smtp_pass,
        smtp_timeout_seconds=_float_env("SMTP_TIMEOUT_SECONDS", 15.0, minimum=1.0),
        from_address=from_addr,
        from_name=from_name,
        daily_limit=_int_env("EMAIL_DAILY_LIMIT", 50, minimum=1),
        send_delay_seconds=_float_env("EMAIL_SEND_DELAY_SECONDS", 2.0, minimum=0.0),
        max_retries=_int_env("EMAIL_MAX_RETRIES", 3, minimum=0),
        retry_base_seconds=_float_env("EMAIL_RETRY_BASE_SECONDS", 30.0, minimum=0.1),
        cooldown_days=_int_env("EMAIL_COOLDOWN_DAYS", 30, minimum=0),
        public_base_url=os.getenv("EMAIL_PUBLIC_BASE_URL", "http://127.0.0.1:8000").strip().rstrip("/"),
        outreach_api_key=os.getenv("EMAIL_OUTREACH_API_KEY", "").strip(),
        allow_local_unauth=_bool_env("EMAIL_OUTREACH_ALLOW_LOCAL_UNAUTH", False),
        llm_provider=raw_llm,
        llm_model=os.getenv("EMAIL_LLM_MODEL", "").strip(),
        worker_poll_seconds=_float_env("EMAIL_WORKER_POLL_SECONDS", 2.0, minimum=0.2),
        default_approval_mode=approval_mode,
    )
