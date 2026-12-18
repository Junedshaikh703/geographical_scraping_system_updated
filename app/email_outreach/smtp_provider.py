"""SMTP Email Provider supporting Gmail App Passwords, STARTTLS, SSL, and local test relays."""
from __future__ import annotations

import smtplib
import socket
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from typing import Callable, Optional

from .config import EmailOutreachSettings, get_email_settings
from .email_provider import (
    BaseEmailProvider,
    OutboundEmailPayload,
    ProviderSendResult,
    ProviderTestResult,
)


class SMTPProvider(BaseEmailProvider):
    """Configurable SMTP provider with safe outcome classification (accepted / transient / permanent / ambiguous)."""

    provider_name = "smtp"

    def __init__(
        self,
        settings: Optional[EmailOutreachSettings] = None,
        smtp_factory: Optional[Callable[..., smtplib.SMTP]] = None,
        smtp_ssl_factory: Optional[Callable[..., smtplib.SMTP_SSL]] = None,
    ):
        self.settings = settings or get_email_settings()
        self._smtp_factory = smtp_factory or smtplib.SMTP
        self._smtp_ssl_factory = smtp_ssl_factory or smtplib.SMTP_SSL

    def is_configured(self) -> bool:
        return self.settings.is_smtp_configured

    def _open_client(self, timeout_seconds: Optional[float] = None) -> smtplib.SMTP:
        timeout = timeout_seconds or self.settings.smtp_timeout_seconds
        host = self.settings.smtp_host
        port = self.settings.smtp_port
        sec = self.settings.smtp_security

        if sec == "ssl":
            ctx = ssl.create_default_context()
            client = self._smtp_ssl_factory(host, port, timeout=timeout, context=ctx)
            client.ehlo()
        else:
            client = self._smtp_factory(host, port, timeout=timeout)
            client.ehlo()
            if sec == "starttls":
                ctx = ssl.create_default_context()
                client.starttls(context=ctx)
                client.ehlo()

        if self.settings.smtp_username and self.settings.smtp_password:
            client.login(self.settings.smtp_username, self.settings.smtp_password)
        return client

    def test_connection(self, timeout_seconds: Optional[float] = None) -> ProviderTestResult:
        if not self.is_configured():
            return ProviderTestResult(
                connected=False,
                configured=False,
                provider=self.provider_name,
                message="SMTP is not configured. Set SMTP_HOST, SMTP_USERNAME, SMTP_PASSWORD, and EMAIL_FROM_ADDRESS in .env.",
                error="smtp_not_configured",
            )
        client: Optional[smtplib.SMTP] = None
        try:
            client = self._open_client(timeout_seconds=timeout_seconds)
            noop_code, noop_msg = client.noop()
            detail = noop_msg.decode("utf-8", errors="ignore") if isinstance(noop_msg, bytes) else str(noop_msg)
            return ProviderTestResult(
                connected=True,
                configured=True,
                provider=self.provider_name,
                message=f"SMTP connection & authentication succeeded ({self.settings.smtp_host}:{self.settings.smtp_port}, NOOP {noop_code} {detail}).",
            )
        except smtplib.SMTPAuthenticationError as exc:
            return ProviderTestResult(
                connected=False,
                configured=True,
                provider=self.provider_name,
                message="SMTP authentication failed. Verify SMTP_USERNAME and App Password.",
                error=f"auth_failed:{exc.smtp_code}",
            )
        except (smtplib.SMTPException, OSError, TimeoutError) as exc:
            return ProviderTestResult(
                connected=False,
                configured=True,
                provider=self.provider_name,
                message=f"SMTP connection failed: {exc}",
                error=f"{type(exc).__name__}:{exc}",
            )
        finally:
            if client is not None:
                try:
                    client.quit()
                except Exception:
                    pass

    def _build_mime_message(self, payload: OutboundEmailPayload) -> tuple[EmailMessage, str, str]:
        envelope_from = self.settings.from_address or payload.from_email
        display_name = payload.from_name or self.settings.from_name
        domain_part = envelope_from.split("@")[-1] if "@" in envelope_from else "dakini.local"
        message_id = make_msgid(domain=domain_part)

        msg = EmailMessage()
        msg["Message-ID"] = message_id
        msg["From"] = formataddr((display_name, envelope_from)) if display_name else envelope_from
        msg["To"] = formataddr((payload.to_name, payload.to_email)) if payload.to_name else payload.to_email
        if payload.reply_to:
            msg["Reply-To"] = payload.reply_to
        msg["Subject"] = payload.subject
        if payload.unsubscribe_url:
            msg["List-Unsubscribe"] = f"<{payload.unsubscribe_url}>"
            msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
        if payload.idempotency_key:
            msg["X-Dakini-Idempotency-Key"] = payload.idempotency_key
        for k, v in (payload.headers or {}).items():
            if k and v and k.lower() not in {"from", "to", "subject", "message-id"}:
                msg[k] = v

        msg.set_content(payload.body_text)
        if payload.body_html:
            msg.add_alternative(payload.body_html, subtype="html")
        return msg, envelope_from, message_id

    def send_email(self, payload: OutboundEmailPayload) -> ProviderSendResult:
        if not self.is_configured():
            return ProviderSendResult(
                outcome="permanent_error",
                provider=self.provider_name,
                error_message="SMTP credentials are not configured.",
                smtp_stage="configuration_check",
            )

        msg, envelope_from, message_id = self._build_mime_message(payload)
        client: Optional[smtplib.SMTP] = None
        stage = "connect_and_auth"

        try:
            client = self._open_client()
            stage = "data_transmit"
            refused = client.send_message(msg, from_addr=envelope_from, to_addrs=[payload.to_email])
            stage = "accepted"
            try:
                client.quit()
            except Exception:
                # Server already accepted the message (250 OK); QUIT errors must never cause a retry.
                pass
            if refused:
                return ProviderSendResult(
                    outcome="permanent_error",
                    provider=self.provider_name,
                    message_id=message_id,
                    error_message=f"Recipient refused: {refused}",
                    smtp_stage="rcpt_refused",
                )
            return ProviderSendResult(
                outcome="accepted",
                provider=self.provider_name,
                message_id=message_id,
                smtp_code=250,
                response_text="Accepted by SMTP relay (250 OK; final inbox delivery not guaranteed)",
                smtp_stage=stage,
            )

        except smtplib.SMTPAuthenticationError as exc:
            return ProviderSendResult(
                outcome="permanent_error",
                provider=self.provider_name,
                smtp_code=int(getattr(exc, "smtp_code", 535) or 535),
                error_message=f"SMTP authentication error: {exc}",
                smtp_stage="auth",
            )

        except smtplib.SMTPRecipientsRefused as exc:
            codes = [v[0] for v in (exc.recipients or {}).values() if isinstance(v, tuple) and v]
            code = int(codes[0]) if codes else 550
            outcome = "transient_error" if 400 <= code < 500 else "permanent_error"
            return ProviderSendResult(
                outcome=outcome,
                provider=self.provider_name,
                smtp_code=code,
                error_message=f"Recipients refused ({code}): {exc.recipients}",
                smtp_stage="rcpt",
            )

        except (smtplib.SMTPSenderRefused, smtplib.SMTPDataError, smtplib.SMTPResponseException) as exc:
            code = int(getattr(exc, "smtp_code", 550) or 550)
            outcome = "transient_error" if 400 <= code < 500 else "permanent_error"
            return ProviderSendResult(
                outcome=outcome,
                provider=self.provider_name,
                smtp_code=code,
                error_message=f"SMTP {code} error during {stage}: {exc}",
                smtp_stage=stage,
            )

        except (smtplib.SMTPServerDisconnected, TimeoutError, socket.timeout, EOFError, OSError) as exc:
            # Critical safety check: if the connection dropped/timed out AFTER starting DATA transmit,
            # the SMTP server may already have accepted the email. Do NOT blindly retry!
            if stage == "data_transmit":
                return ProviderSendResult(
                    outcome="ambiguous",
                    provider=self.provider_name,
                    message_id=message_id,
                    error_message=(
                        f"Ambiguous SMTP outcome during DATA transmission ({type(exc).__name__}: {exc}). "
                        "Provider may have already accepted the message; automatic retry suppressed."
                    ),
                    smtp_stage="post_data_ack_lost",
                )
            return ProviderSendResult(
                outcome="transient_error",
                provider=self.provider_name,
                error_message=f"Transient SMTP connection failure during {stage}: {exc}",
                smtp_stage=stage,
            )

        except smtplib.SMTPException as exc:
            if stage == "data_transmit":
                return ProviderSendResult(
                    outcome="ambiguous",
                    provider=self.provider_name,
                    message_id=message_id,
                    error_message=f"Ambiguous SMTP error during DATA transmission: {exc}",
                    smtp_stage="post_data_ack_lost",
                )
            return ProviderSendResult(
                outcome="transient_error",
                provider=self.provider_name,
                error_message=f"SMTP error during {stage}: {exc}",
                smtp_stage=stage,
            )

        finally:
            if client is not None and stage != "accepted":
                try:
                    client.close()
                except Exception:
                    pass
