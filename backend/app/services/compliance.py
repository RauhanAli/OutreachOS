"""Suppression list, unsubscribe links and outbound-email compliance helpers."""

import re
import uuid
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import make_signed_token, read_signed_token
from app.models import Contact, EmailMessage, Enrollment, SuppressionEntry
from app.models.enums import EnrollmentStatus, MessageStatus

UNSUB_PURPOSE = "unsubscribe"


def unsubscribe_token(workspace_id: uuid.UUID, email: str) -> str:
    return make_signed_token(f"{workspace_id}:{email.lower()}", UNSUB_PURPOSE)


def parse_unsubscribe_token(token: str) -> tuple[uuid.UUID, str] | None:
    raw = read_signed_token(token, UNSUB_PURPOSE)
    if not raw or ":" not in raw:
        return None
    ws, email = raw.split(":", 1)
    try:
        return uuid.UUID(ws), email
    except ValueError:
        return None


def unsubscribe_url(workspace_id: uuid.UUID, email: str) -> str:
    return f"{settings.api_base_url}/api/v1/public/unsubscribe/{unsubscribe_token(workspace_id, email)}"


def is_suppressed(db: Session, workspace_id: uuid.UUID, email: str | None) -> bool:
    if not email:
        return False
    return db.scalar(select(SuppressionEntry.id).where(SuppressionEntry.workspace_id == workspace_id,
                                                       SuppressionEntry.email == email.lower())) is not None


def suppress(db: Session, workspace_id: uuid.UUID, email: str, reason: str, source: str, note: str | None = None) -> bool:
    """Add to the suppression list and immediately stop all marketing to this address. Idempotent.
    Returns True if a new entry was created."""
    email = email.strip().lower()
    created = False
    if not is_suppressed(db, workspace_id, email):
        db.add(SuppressionEntry(workspace_id=workspace_id, email=email, reason=reason, source=source, note=note))
        created = True
    contacts = db.scalars(select(Contact).where(Contact.workspace_id == workspace_id, Contact.email == email)).all()
    new_status = {"unsubscribe": "unsubscribed", "complaint": "unsubscribed", "bounce": "bounced"}.get(reason)
    for c in contacts:
        if new_status:
            c.status = new_status
        enr_status = EnrollmentStatus.bounced.value if reason == "bounce" else EnrollmentStatus.unsubscribed.value
        db.execute(update(Enrollment).where(Enrollment.contact_id == c.id, Enrollment.workspace_id == workspace_id,
                                            Enrollment.status.in_(["drafting", "pending_approval", "active"]))
                   .values(status=enr_status, next_send_at=None))
        db.execute(update(EmailMessage).where(
            EmailMessage.contact_id == c.id, EmailMessage.workspace_id == workspace_id,
            EmailMessage.status.in_([MessageStatus.draft.value, MessageStatus.pending_approval.value, MessageStatus.approved.value]))
            .values(status=MessageStatus.cancelled.value, error=f"Suppressed: {reason}"))
    db.flush()
    return created


UNSUBSCRIBE_RE = re.compile(
    r"\b(unsubscribe|remove me|take me off|stop (emailing|e-mailing|contacting|sending)|do not (contact|email)|"
    r"don'?t (contact|email) me|opt[- ]?out|no more emails|abmelden|désinscri|darse de baja)\b", re.I)


def detect_unsubscribe(text: str) -> bool:
    # Only look at the new part of the reply, not quoted history (which contains our own unsubscribe footer).
    return bool(UNSUBSCRIBE_RE.search(strip_quoted(text)))


def strip_quoted(text: str) -> str:
    lines = []
    for line in (text or "").splitlines():
        if line.strip().startswith(">"):
            continue
        if re.match(r"^\s*(On .+ wrote:|-----Original Message-----|From: .+@)", line):
            break
        lines.append(line)
    return "\n".join(lines).strip()


AUTO_REPLY_SUBJECT = re.compile(r"^(out of (the )?office|automatic reply|auto[- ]?reply|autoreply|abwesenheit|absence)", re.I)


def is_auto_reply(subject: str, headers: dict) -> bool:
    h = {k.lower(): str(v).lower() for k, v in (headers or {}).items()}
    if h.get("auto-submitted", "no") not in ("no", ""):
        return True
    if "x-autoreply" in h or "x-autorespond" in h or h.get("precedence") in ("auto_reply", "bulk", "junk"):
        return True
    return bool(AUTO_REPLY_SUBJECT.search(subject or ""))


def footer(workspace) -> str:
    s = workspace.settings or {}
    legal = s.get("company_legal_name") or workspace.name
    return f"\n\n--\n{legal}, {s.get('postal_address', '')}\nNot relevant? Reply \"unsubscribe\" or click: {{unsubscribe_url}}"


def compliance_gaps(workspace) -> list[str]:
    s = workspace.settings or {}
    gaps = []
    if not (s.get("postal_address") or "").strip():
        gaps.append("Postal address (required by anti-spam laws such as CAN-SPAM)")
    if not (s.get("sender_email") or "").strip():
        gaps.append("Sender email address")
    if not (s.get("sender_name") or "").strip():
        gaps.append("Sender name")
    return gaps


def now() -> datetime:
    return datetime.now(UTC)
