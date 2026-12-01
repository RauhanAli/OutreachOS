import uuid
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import parsedate_to_datetime

from selectolax.lexbor import LexborHTMLParser as HTMLParser


def _body_text(msg: EmailMessage) -> str:
    part = msg.get_body(preferencelist=("plain",))
    if part is not None:
        return part.get_content()
    part = msg.get_body(preferencelist=("html",))
    if part is not None:
        return HTMLParser(part.get_content()).text(separator="\n", strip=True)
    return ""


def to_inbound(msg: EmailMessage, source: str):
    from app.services.inbox import InboundEmail

    if not msg["From"]:
        return None
    try:
        received = parsedate_to_datetime(msg["Date"]).astimezone(UTC) if msg["Date"] else datetime.now(UTC)
    except (TypeError, ValueError):
        received = datetime.now(UTC)
    refs = (msg.get("References") or "").split()
    headers = {k: str(v) for k, v in msg.items() if k.lower() in (
        "auto-submitted", "x-autoreply", "x-autorespond", "precedence", "x-auto-response-suppress", "to", "cc")}
    return InboundEmail(
        from_email=str(msg["From"]), subject=str(msg["Subject"] or ""), text=_body_text(msg)[:50_000],
        message_id=str(msg["Message-ID"] or f"<generated-{uuid.uuid4().hex}>").strip(),
        in_reply_to=(str(msg["In-Reply-To"]).strip() if msg["In-Reply-To"] else None), references=refs,
        headers=headers, received_at=received, to_email=str(msg["To"] or ""), source=source,
    )
