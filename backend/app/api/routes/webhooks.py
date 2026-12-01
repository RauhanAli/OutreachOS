"""Inbound webhooks. Every endpoint verifies the sender's signature before parsing, and records processed event
ids so provider retries are idempotent."""

import base64
import hashlib
import hmac
import json
import re
import time
from datetime import UTC, datetime
from functools import lru_cache
from urllib.parse import urlsplit

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import get_db
from app.core.errors import AppError, NotConfigured
from app.core.logging import log
from app.models import EmailEvent, EmailMessage, WebhookEvent
from app.models.enums import MessageStatus
from app.services import billing
from app.services.compliance import suppress
from app.services.inbox import InboundEmail, ingest
from app.workers import tasks

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


def _first_time(db: Session, provider: str, event_id: str, event_type: str) -> bool:
    try:
        with db.begin_nested():
            db.add(WebhookEvent(provider=provider, event_id=event_id[:200], event_type=event_type[:100]))
        return True
    except IntegrityError:
        return False


# --- Stripe ------------------------------------------------------------------------------------

@router.post("/stripe")
async def stripe_webhook(request: Request, stripe_signature: str | None = Header(None), db: Session = Depends(get_db)):
    event = billing.verify_webhook(await request.body(), stripe_signature)
    if _first_time(db, "stripe", event["id"], event["type"]):
        billing.handle_event(db, event.to_dict())
    db.commit()
    return {"received": True}


# --- Email delivery events ---------------------------------------------------------------------

def apply_delivery_event(db: Session, provider: str, provider_message_id: str, etype: str, event_id: str | None,
                         occurred_at: datetime, payload: dict, permanent_bounce: bool = True) -> None:
    msg = db.scalar(select(EmailMessage).where(EmailMessage.provider_message_id == provider_message_id))
    if not msg:
        return
    if event_id and not _first_time(db, provider, event_id, etype):
        return
    db.add(EmailEvent(workspace_id=msg.workspace_id, message_id=msg.id, type=etype, provider=provider,
                      provider_event_id=event_id, occurred_at=occurred_at, payload=payload))
    if etype == "delivered" and msg.status == MessageStatus.sent.value:
        msg.status = MessageStatus.delivered.value
    elif etype == "bounced":
        msg.status = MessageStatus.bounced.value
        if permanent_bounce:
            suppress(db, msg.workspace_id, msg.to_email, "bounce", source=f"{provider}:{provider_message_id}")
    elif etype == "complained":
        msg.status = MessageStatus.complained.value
        suppress(db, msg.workspace_id, msg.to_email, "complaint", source=f"{provider}:{provider_message_id}")


RESEND_TYPES = {"email.sent": None, "email.delivered": "delivered", "email.bounced": "bounced",
                "email.complained": "complained", "email.failed": "failed"}


@router.post("/resend")
async def resend_webhook(request: Request, db: Session = Depends(get_db)):
    from svix.webhooks import Webhook, WebhookVerificationError

    if not settings.resend_webhook_secret:
        raise NotConfigured("RESEND_WEBHOOK_SECRET is not set")
    body = await request.body()
    try:
        Webhook(settings.resend_webhook_secret).verify(body, dict(request.headers))
        payload = json.loads(body)
    except WebhookVerificationError as exc:
        raise AppError("Invalid signature", code="invalid_signature") from exc
    etype = RESEND_TYPES.get(payload.get("type"))
    data = payload.get("data") or {}
    if etype and data.get("email_id"):
        bounce_type = ((data.get("bounce") or {}).get("type") or "").lower()
        apply_delivery_event(db, "resend", data["email_id"], etype, request.headers.get("svix-id"),
                             datetime.now(UTC), {"type": payload.get("type"), "bounce": data.get("bounce")},
                             permanent_bounce=bounce_type not in ("transient", "temporary"))
    db.commit()
    return {"received": True}


_SNS_HOST = re.compile(r"^sns\.[a-z0-9-]+\.amazonaws\.com(\.cn)?$")


@lru_cache(maxsize=16)
def _sns_cert(url: str) -> x509.Certificate:
    return x509.load_pem_x509_certificate(httpx.get(url, timeout=10).content)


def verify_sns(msg: dict) -> None:
    cert_url = msg.get("SigningCertURL", "")
    parts = urlsplit(cert_url)
    if parts.scheme != "https" or not _SNS_HOST.match(parts.hostname or "") or not parts.path.endswith(".pem"):
        raise AppError("Untrusted SNS certificate URL", code="invalid_signature")
    if msg.get("Type") == "Notification":
        keys = ["Message", "MessageId", "Subject", "Timestamp", "TopicArn", "Type"]
    else:
        keys = ["Message", "MessageId", "SubscribeURL", "Timestamp", "Token", "TopicArn", "Type"]
    to_sign = "".join(f"{k}\n{msg[k]}\n" for k in keys if k in msg).encode()
    algo = hashes.SHA256() if msg.get("SignatureVersion") == "2" else hashes.SHA1()  # noqa: S303 - SNS v1 uses SHA1
    try:
        _sns_cert(cert_url).public_key().verify(base64.b64decode(msg["Signature"]), to_sign, padding.PKCS1v15(), algo)
    except Exception as exc:  # noqa: BLE001
        raise AppError("Invalid SNS signature", code="invalid_signature") from exc


SES_TYPES = {"Delivery": "delivered", "Bounce": "bounced", "Complaint": "complained", "Reject": "failed"}


@router.post("/ses")
async def ses_webhook(request: Request, db: Session = Depends(get_db)):
    if not settings.ses_sns_topic_arn:
        raise NotConfigured("SES_SNS_TOPIC_ARN is not set")
    try:
        msg = json.loads(await request.body())
    except ValueError as exc:
        raise AppError("Malformed SNS message", code="invalid_signature") from exc
    if not isinstance(msg, dict):
        raise AppError("Malformed SNS message", code="invalid_signature")
    # A valid SNS signature only proves AWS sent the message, not that it came from OUR topic: any AWS account can
    # subscribe this URL to its own topic. Pin the topic before trusting (or confirming) anything.
    if msg.get("TopicArn") != settings.ses_sns_topic_arn:
        raise AppError("Unexpected SNS topic", code="invalid_signature")
    verify_sns(msg)
    if msg.get("Type") == "SubscriptionConfirmation":
        sub_url = msg.get("SubscribeURL", "")
        if (urlsplit(sub_url).hostname or "").endswith(".amazonaws.com"):
            httpx.get(sub_url, timeout=10)
        return {"confirmed": True}
    if msg.get("Type") != "Notification":
        return {"ignored": True}
    event = json.loads(msg["Message"])
    kind = event.get("eventType") or event.get("notificationType")
    etype = SES_TYPES.get(kind)
    mail_id = (event.get("mail") or {}).get("messageId")
    if etype and mail_id:
        permanent = ((event.get("bounce") or {}).get("bounceType") == "Permanent")
        apply_delivery_event(db, "ses", mail_id, etype, msg.get("MessageId"), datetime.now(UTC),
                             {"eventType": kind, "bounce": event.get("bounce"), "complaint": event.get("complaint")},
                             permanent_bounce=permanent)
    db.commit()
    return {"received": True}


# --- Generic inbound email (signed) ------------------------------------------------------------

@router.post("/inbound-email")
async def inbound_email(request: Request, x_outreachos_timestamp: str = Header(...),
                        x_outreachos_signature: str = Header(...), db: Session = Depends(get_db)):
    """Accepts a parsed inbound email from any mail-routing service. Signature: hex HMAC-SHA256 of
    "{timestamp}.{raw body}" with INBOUND_WEBHOOK_SECRET; timestamp must be within 5 minutes."""
    if not settings.inbound_webhook_secret:
        raise NotConfigured("INBOUND_WEBHOOK_SECRET is not set")
    body = await request.body()
    try:
        ts = int(x_outreachos_timestamp)
    except ValueError as exc:
        raise AppError("Bad timestamp", code="invalid_signature") from exc
    if abs(time.time() - ts) > 300:
        raise AppError("Stale request", code="invalid_signature")
    expected = hmac.new(settings.inbound_webhook_secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, x_outreachos_signature.removeprefix("sha256=")):
        raise AppError("Invalid signature", code="invalid_signature")
    data = json.loads(body)
    reply = ingest(db, InboundEmail(
        from_email=data["from"], subject=data.get("subject", ""), text=data.get("text", ""),
        message_id=data["message_id"], in_reply_to=data.get("in_reply_to"), references=data.get("references") or [],
        headers=data.get("headers") or {}, to_email=data.get("to"), source="webhook"))
    db.commit()
    if reply and not reply.category:
        tasks.process_reply.delay(str(reply.id))
    log.info("inbound_email", matched=bool(reply))
    return {"received": True, "matched": bool(reply)}
