"""Outbound email transports. All share one interface so the dispatcher is provider-agnostic.

- dev_sink: development only. Nothing leaves the machine; results are flagged `simulated`.
- resend:   Resend HTTP API (idempotency key supported natively).
- ses:      Amazon SES v2 raw send (headers such as List-Unsubscribe preserved).
"""

import uuid
from dataclasses import dataclass, field
from email.message import EmailMessage as MimeMessage
from email.utils import formataddr

import httpx

from app.core.config import settings
from app.core.logging import log


@dataclass
class OutboundEmail:
    to: str
    from_email: str
    from_name: str
    subject: str
    text: str
    reply_to: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    idempotency_key: str | None = None


@dataclass
class SendResult:
    provider_message_id: str
    transport: str
    simulated: bool = False


class TransportError(Exception):
    """`permanent`: retrying the same message won't help. `kind` (for monitoring): auth | config | rejected |
    transient."""

    def __init__(self, message: str, *, permanent: bool = False, kind: str | None = None):
        super().__init__(message)
        self.permanent = permanent
        self.kind = kind or ("rejected" if permanent else "transient")


class Transport:
    name = "base"
    real = True  # whether mail actually leaves the system

    def send(self, email: OutboundEmail) -> SendResult:  # pragma: no cover - interface
        raise NotImplementedError


class DevSinkTransport(Transport):
    name = "dev_sink"
    real = False

    def send(self, email: OutboundEmail) -> SendResult:
        log.info("dev_sink_email", to=email.to, subject=email.subject, chars=len(email.text))
        return SendResult(provider_message_id=f"devsink-{uuid.uuid4().hex}", transport=self.name, simulated=True)


class ResendTransport(Transport):
    name = "resend"

    def __init__(self, api_key: str):
        self.api_key = api_key

    def send(self, email: OutboundEmail) -> SendResult:
        payload = {
            "from": formataddr((email.from_name, email.from_email)) if email.from_name else email.from_email,
            "to": [email.to],
            "subject": email.subject,
            "text": email.text,
            "headers": email.headers,
        }
        if email.reply_to:
            payload["reply_to"] = email.reply_to
        headers = {"Authorization": f"Bearer {self.api_key}"}
        if email.idempotency_key:
            headers["Idempotency-Key"] = email.idempotency_key
        try:
            resp = httpx.post("https://api.resend.com/emails", json=payload, headers=headers, timeout=20)
        except httpx.HTTPError as exc:
            raise TransportError(f"Resend unreachable: {exc}") from exc
        if resp.status_code >= 400:
            from app.integrations.email.domains import ResendDomains

            classified = ResendDomains.classify(resp.status_code, resp)
            kind = "auth" if classified.kind == "auth" else "transient" if classified.transient else "rejected"
            # Auth failures are platform-wide and fixable: keep the message retryable rather than failing it.
            permanent = kind == "rejected" and resp.status_code in (400, 403, 422)
            raise TransportError(f"Resend error {resp.status_code}: {resp.text[:300]}", permanent=permanent, kind=kind)
        return SendResult(provider_message_id=resp.json()["id"], transport=self.name)


class SESTransport(Transport):
    name = "ses"

    def __init__(self, region: str, configuration_set: str | None = None):
        import boto3

        self.client = boto3.client("sesv2", region_name=region)
        self.configuration_set = configuration_set

    def send(self, email: OutboundEmail) -> SendResult:
        from botocore.exceptions import BotoCoreError, ClientError

        msg = MimeMessage()
        msg["From"] = formataddr((email.from_name, email.from_email))
        msg["To"] = email.to
        msg["Subject"] = email.subject
        if email.reply_to:
            msg["Reply-To"] = email.reply_to
        for k, v in email.headers.items():
            msg[k] = v
        msg.set_content(email.text)
        kwargs: dict = {"Content": {"Raw": {"Data": msg.as_bytes()}}}
        if self.configuration_set:
            kwargs["ConfigurationSetName"] = self.configuration_set
        try:
            resp = self.client.send_email(**kwargs)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in ("AccessDenied", "AccessDeniedException", "UnrecognizedClientException", "InvalidClientTokenId",
                        "SignatureDoesNotMatch", "ExpiredToken", "ExpiredTokenException"):
                raise TransportError(f"SES error {code}", kind="auth") from exc
            if code in ("AccountSendingPausedException", "SendingPausedException"):
                raise TransportError(f"SES error {code}: sending is paused for the account", kind="config") from exc
            raise TransportError(f"SES error {code}", permanent=code in ("MessageRejected", "BadRequestException")) from exc
        except BotoCoreError as exc:
            raise TransportError(f"SES unreachable: {exc}") from exc
        return SendResult(provider_message_id=resp["MessageId"], transport=self.name)


def get_transport() -> Transport:
    if settings.email_transport == "resend":
        if not settings.resend_api_key:
            raise TransportError("RESEND_API_KEY is not configured", permanent=True, kind="config")
        return ResendTransport(settings.resend_api_key)
    if settings.email_transport == "ses":
        return SESTransport(settings.aws_region, settings.ses_configuration_set)
    return DevSinkTransport()


def send_system_email(to: str, subject: str, text: str) -> SendResult:
    """Transactional mail (password reset, invitations). Uses the platform transport and sender."""
    sender = f"no-reply@{settings.message_id_domain}"
    return get_transport().send(OutboundEmail(to=to, from_email=sender, from_name=settings.app_name, subject=subject, text=text))
