"""Inbound replies: match to outbound mail, deterministic guards, AI classification, policy-gated responses."""

import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.agents.definitions import REPLY_AGENT, ReplyInput
from app.agents.llm import AgentError, run_agent
from app.core.errors import AppError, NotFound
from app.core.logging import log
from app.integrations.email.transports import TransportError, get_transport
from app.models import Contact, EmailEvent, EmailMessage, Enrollment, Opportunity, Reply, Task, Workspace
from app.models.enums import EnrollmentStatus, MessageStatus
from app.services.business import get_profile, seller_summary
from app.services.campaigns import build_outbound, upsert_conversation
from app.services.compliance import detect_unsubscribe, is_auto_reply, is_suppressed, strip_quoted, suppress

SENSITIVE_CATEGORIES = {"unsubscribe", "not_interested", "other"}  # never auto-respond


@dataclass
class InboundEmail:
    from_email: str
    subject: str
    text: str
    message_id: str
    in_reply_to: str | None = None
    references: list[str] = field(default_factory=list)
    headers: dict = field(default_factory=dict)
    received_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    to_email: str | None = None
    source: str = "webhook"
    simulated: bool = False


_ADDR = re.compile(r"<?([^<>\s]+@[^<>\s]+)>?")


def parse_addr(value: str) -> str:
    m = _ADDR.search(value or "")
    return (m.group(1) if m else value or "").strip().lower()


def match_outbound(db: Session, email: InboundEmail, workspace_id: uuid.UUID | None = None) -> EmailMessage | None:
    ids = [i.strip() for i in [email.in_reply_to, *email.references] if i and i.strip()]
    if ids:
        q = select(EmailMessage).where(EmailMessage.message_id_header.in_(ids))
        if workspace_id:
            q = q.where(EmailMessage.workspace_id == workspace_id)
        msg = db.scalar(q.order_by(EmailMessage.sent_at.desc()).limit(1))
        if msg:
            return msg
    if workspace_id:
        return db.scalar(select(EmailMessage).where(EmailMessage.workspace_id == workspace_id,
                                                    EmailMessage.to_email == parse_addr(email.from_email),
                                                    EmailMessage.sent_at.isnot(None))
                         .order_by(EmailMessage.sent_at.desc()).limit(1))
    return None


def ingest(db: Session, email: InboundEmail, workspace_id: uuid.UUID | None = None) -> Reply | None:
    """Store an inbound email. Returns the Reply (new or existing) or None if it can't be attributed to a workspace."""
    original = match_outbound(db, email, workspace_id)
    ws_id = workspace_id or (original.workspace_id if original else None)
    if not ws_id:
        log.info("inbound_unmatched", from_email=parse_addr(email.from_email))
        return None
    existing = db.scalar(select(Reply).where(Reply.workspace_id == ws_id, Reply.provider_message_id == email.message_id))
    if existing:
        return existing
    from_addr = parse_addr(email.from_email)
    contact = db.get(Contact, original.contact_id) if original else db.scalar(
        select(Contact).where(Contact.workspace_id == ws_id, Contact.email == from_addr))
    if not original and not contact:
        # A polled mailbox also receives newsletters, receipts and personal mail. Mail that answers none of our
        # messages and comes from no known prospect is not a reply: don't store it or spend AI classifying it.
        log.info("inbound_ignored_unrelated", source=email.source)
        return None
    conv = upsert_conversation(db, ws_id, contact.id, original.campaign_id if original else None, email.subject) if contact else None
    reply = Reply(workspace_id=ws_id, conversation_id=conv.id if conv else None, contact_id=contact.id if contact else None,
                  in_reply_to_message_id=original.id if original else None, from_email=from_addr,
                  subject=(email.subject or "")[:500], body_text=(email.text or "")[:50_000],
                  headers={k: str(v)[:500] for k, v in list((email.headers or {}).items())[:50]},
                  provider_message_id=email.message_id[:300], received_at=email.received_at, source=email.source,
                  simulated=email.simulated)
    db.add(reply)
    if conv:
        conv.last_message_at, conv.unread, conv.status = email.received_at, True, "needs_review"
    db.flush()
    return reply


def process_reply(db: Session, reply: Reply) -> Reply:
    """Classify a stored reply and apply side effects. Implemented as a LangGraph flow (see agents.graphs)."""
    from app.agents.graphs import run_reply_graph

    return run_reply_graph(db, reply)


# --- graph node implementations ----------------------------------------------------------------

def apply_rule_guards(db: Session, reply: Reply) -> bool:
    """Deterministic handling that must never depend on a model. Returns True if the reply was fully handled."""
    if detect_unsubscribe(reply.body_text) or detect_unsubscribe(reply.subject):
        reply.category, reply.confidence, reply.classification_basis = "unsubscribe", 1.0, "rule"
        reply.classification_reasoning = "Unsubscribe request detected by rule; address suppressed immediately."
        reply.requires_review, reply.response_status = False, "none"
        suppress(db, reply.workspace_id, reply.from_email, "unsubscribe", source=f"reply:{reply.id}")
        reply.handled_at = datetime.now(UTC)
        return True
    if is_auto_reply(reply.subject, reply.headers):
        reply.category, reply.confidence, reply.classification_basis = "out_of_office", 0.95, "rule"
        reply.classification_reasoning = "Automatic reply detected from headers/subject; sequence continues."
        reply.requires_review, reply.response_status = False, "none"
        reply.handled_at = datetime.now(UTC)
        return True
    return False


def stop_sequence_on_reply(db: Session, reply: Reply) -> None:
    if not reply.contact_id:
        return
    contact = db.get(Contact, reply.contact_id)
    if contact.status not in ("unsubscribed", "bounced", "interested", "meeting", "opportunity", "customer"):
        contact.status = "replied"
    enrollments = db.scalars(select(Enrollment).where(Enrollment.contact_id == contact.id,
                                                      Enrollment.workspace_id == reply.workspace_id,
                                                      Enrollment.status.in_(["active", "pending_approval"]))).all()
    for enr in enrollments:
        enr.status, enr.next_send_at = EnrollmentStatus.replied.value, None
        db.execute(update(EmailMessage).where(EmailMessage.enrollment_id == enr.id,
                                              EmailMessage.status.in_(["pending_approval", "approved", "draft"]))
                   .values(status=MessageStatus.cancelled.value, error="Contact replied"))


def classify(db: Session, reply: Reply) -> None:
    ws = db.get(Workspace, reply.workspace_id)
    original = db.get(EmailMessage, reply.in_reply_to_message_id) if reply.in_reply_to_message_id else None
    contact = db.get(Contact, reply.contact_id) if reply.contact_id else None
    try:
        result = run_agent(db, ws.id, REPLY_AGENT, ReplyInput(
            seller_profile=seller_summary(get_profile(db, ws.id), ws),
            original_subject=original.subject if original else "", original_body=original.body_text if original else "",
            reply_text=strip_quoted(reply.body_text) or reply.body_text, contact_name=contact.full_name if contact else "",
            sender_name=ws.settings.get("sender_name") or ""), subject_type="reply", subject_id=reply.id)
    except AgentError as exc:
        reply.category, reply.classification_basis, reply.requires_review = "other", "ai", True
        reply.review_reason = f"Classification failed: {exc.message[:150]}"
        return
    out = result.output
    reply.category, reply.confidence, reply.classification_basis = out.category, out.confidence, "ai"
    reply.classification_reasoning = out.reasoning + (" (simulated)" if result.simulated else "")
    reply.suggested_response = out.suggested_response or None
    reply.agent_run_id = result.run.id
    reply.extra = {**(reply.extra or {}), "needs_human_input": out.needs_human_input}
    if out.follow_up_date:
        try:
            reply.follow_up_date = datetime.combine(date.fromisoformat(out.follow_up_date), datetime.min.time(), UTC)
        except ValueError:
            pass
    if out.category == "unsubscribe":  # model caught an unsubscribe the rules missed
        suppress(db, ws.id, reply.from_email, "unsubscribe", source=f"reply-ai:{reply.id}")


def apply_crm_effects(db: Session, reply: Reply) -> None:
    if not reply.contact_id:
        return
    contact = db.get(Contact, reply.contact_id)
    cat = reply.category
    if cat in ("interested", "meeting_requested", "need_more_info"):
        contact.status = "meeting" if cat == "meeting_requested" else "interested"
        opp = db.scalar(select(Opportunity).where(Opportunity.contact_id == contact.id, Opportunity.workspace_id == reply.workspace_id,
                                                  Opportunity.stage.notin_(["won", "lost"])))
        if not opp:
            original = db.get(EmailMessage, reply.in_reply_to_message_id) if reply.in_reply_to_message_id else None
            company = contact.company
            db.add(Opportunity(workspace_id=reply.workspace_id, contact_id=contact.id, company_id=contact.company_id,
                               campaign_id=original.campaign_id if original else None, source_reply_id=reply.id,
                               title=f"{company.name if company else contact.full_name} — {contact.full_name}",
                               # A *requested* meeting is not a booked one: analytics counts meetings as measured, so
                               # only a person (or a confirmed booking) may move the deal to meeting_scheduled.
                               stage="new", meeting_status="requested" if cat == "meeting_requested" else None))
            contact.status = "opportunity" if cat != "meeting_requested" else "meeting"
    elif cat == "follow_up_later":
        due = reply.follow_up_date or (datetime.now(UTC) + timedelta(days=30))
        db.add(Task(workspace_id=reply.workspace_id, contact_id=contact.id, title=f"Follow up with {contact.full_name}",
                    kind="follow_up", due_at=due))
    elif cat == "not_interested":
        contact.status = "disqualified"
    db.flush()


def apply_response_policy(db: Session, reply: Reply) -> None:
    """Auto-send only when the workspace explicitly allows this category, confidence is high, nothing needs a human,
    and the address isn't suppressed. Otherwise queue for review."""
    ws = db.get(Workspace, reply.workspace_id)
    s = ws.settings or {}
    allowed = set(s.get("auto_send_reply_categories") or [])
    min_conf = float(s.get("auto_send_min_confidence", 0.9))
    needs_human = (reply.extra or {}).get("needs_human_input") or []
    reasons = []
    if not reply.suggested_response:
        reasons.append("no suggested response")
    if reply.category in SENSITIVE_CATEGORIES:
        reasons.append(f"category '{reply.category}' always needs a human")
    elif reply.category not in allowed:
        reasons.append(f"auto-send not enabled for '{reply.category}'")
    if (reply.confidence or 0) < min_conf:
        reasons.append(f"confidence {reply.confidence or 0:.2f} below {min_conf}")
    if needs_human:
        reasons.append("needs human input: " + "; ".join(needs_human)[:120])
    if is_suppressed(db, ws.id, reply.from_email):
        reasons.append("address suppressed")
    if reasons or not reply.suggested_response:
        reply.requires_review = True
        reply.review_reason = "; ".join(reasons)[:200]
        reply.response_status = "pending_review" if reply.suggested_response else "none"
        return
    try:
        send_response(db, ws, reply, reply.suggested_response, actor_id=None)
        reply.requires_review = False
        reply.review_reason = "auto-sent by policy"
    except AppError as exc:
        reply.requires_review, reply.review_reason, reply.response_status = True, exc.message[:200], "pending_review"


def send_response(db: Session, ws: Workspace, reply: Reply, body: str, actor_id: uuid.UUID | None) -> EmailMessage:
    if is_suppressed(db, ws.id, reply.from_email):
        raise AppError("This address is suppressed; no further email can be sent.", code="suppressed")
    if not reply.contact_id:
        raise AppError("Reply is not linked to a contact.", code="no_contact")
    original = db.get(EmailMessage, reply.in_reply_to_message_id) if reply.in_reply_to_message_id else None
    from app.models import Campaign
    from app.services.sending_identity import authorize_sender

    campaign = db.get(Campaign, original.campaign_id) if original and original.campaign_id else None
    transport = get_transport()
    # Same rule as campaign sends: the From domain must be this workspace's, verified and not suspended.
    authorize_sender(db, ws.id, (campaign.sender_email if campaign else None) or ws.settings.get("sender_email"),
                     transport.name)
    subject = reply.subject if reply.subject.lower().startswith("re:") else f"Re: {reply.subject}"
    from app.core.config import settings

    msg = EmailMessage(workspace_id=ws.id, campaign_id=original.campaign_id if original else None, contact_id=reply.contact_id,
                       conversation_id=reply.conversation_id, to_email=reply.from_email, subject=subject[:500],
                       body_text=body.strip(), status=MessageStatus.approved.value, approved_by=actor_id,
                       approved_at=datetime.now(UTC), in_reply_to_reply_id=reply.id,
                       message_id_header=f"<{uuid.uuid4().hex}@{settings.message_id_domain}>")
    db.add(msg)
    db.flush()
    outbound = build_outbound(ws, campaign, msg, None)
    outbound.headers["In-Reply-To"] = reply.provider_message_id
    outbound.headers["References"] = " ".join(filter(None, [original.message_id_header if original else None, reply.provider_message_id]))
    try:
        result = transport.send(outbound)
    except TransportError as exc:
        msg.status, msg.error = MessageStatus.failed.value, str(exc)[:500]
        raise AppError(f"Sending failed: {exc}", code="send_failed") from exc
    now = datetime.now(UTC)
    msg.status, msg.sent_at, msg.transport, msg.provider_message_id = "sent", now, result.transport, result.provider_message_id
    msg.from_email, msg.simulated = outbound.from_email or "", result.simulated
    db.add(EmailEvent(workspace_id=ws.id, message_id=msg.id, type="sent", provider=result.transport, occurred_at=now,
                      simulated=result.simulated))
    reply.response_status, reply.handled_at, reply.handled_by = "sent", now, actor_id
    return msg


def get_reply(db: Session, ctx, reply_id: uuid.UUID) -> Reply:
    r = db.scalar(select(Reply).where(Reply.id == reply_id, Reply.workspace_id == ctx.workspace_id))
    if not r:
        raise NotFound("Reply not found")
    return r


def reclassify(db: Session, ctx, reply: Reply, category: str) -> Reply:
    from app.models.enums import ReplyCategory

    if category not in ReplyCategory.__members__:
        raise AppError("Unknown category", code="invalid_category")
    reply.category, reply.classification_basis, reply.confidence = category, "human", 1.0
    reply.classification_reasoning = f"Set manually by {ctx.user.email}"
    if category == "unsubscribe":
        suppress(db, ctx.workspace_id, reply.from_email, "unsubscribe", source=f"manual:{reply.id}")
    apply_crm_effects(db, reply)
    return reply


def unread_filter():
    return or_(Reply.handled_at.is_(None), Reply.requires_review.is_(True))
