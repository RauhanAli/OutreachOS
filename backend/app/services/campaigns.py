"""Campaigns: sequences, enrollment, AI drafting, approval, launch and the send dispatcher."""

import re
import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents.definitions import PERSONALIZATION_AGENT, PersonalizationInput
from app.agents.llm import run_agent
from app.core.config import settings
from app.core.errors import AppError, Forbidden, NotFound
from app.core.logging import log
from app.integrations.email.transports import OutboundEmail, TransportError, get_transport
from app.models import (
    Campaign,
    Contact,
    Conversation,
    EmailEvent,
    EmailMessage,
    Enrollment,
    Job,
    SequenceStep,
    Workspace,
)
from app.models.enums import CampaignStatus, EnrollmentStatus, MessageStatus, Role
from app.services import usage
from app.services.audit import audit_ctx
from app.services.business import get_profile, seller_summary
from app.services.compliance import compliance_gaps, footer, is_suppressed, unsubscribe_url
from app.services.research import latest_research
from app.services.sending_identity import SenderNotAuthorized, authorize_sender

SENDABLE_EMAIL_STATUSES = {"verified", "unverified", "demo"}  # guessed/invalid/unavailable are never sent to
CLICHES = ["hope this email finds you well", "i came across your profile", "synergy", "game-changer", "game changer",
           "revolutionary", "touch base", "circle back", "just checking in", "i wanted to reach out"]
SPAMMY = ["free!!!", "act now", "guarantee", "100% free", "risk-free", "click here", "limited time", "$$$"]


def get_campaign(db: Session, ctx, campaign_id: uuid.UUID) -> Campaign:
    c = db.scalar(select(Campaign).where(Campaign.id == campaign_id, Campaign.workspace_id == ctx.workspace_id))
    if not c:
        raise NotFound("Campaign not found")
    return c


def set_steps(db: Session, campaign: Campaign, steps: list[dict]) -> None:
    if campaign.status not in (CampaignStatus.draft.value, CampaignStatus.paused.value):
        raise AppError("Steps can only be edited while the campaign is a draft or paused.", code="campaign_locked")
    if not 1 <= len(steps) <= 6:
        raise AppError("A sequence needs 1-6 steps.", code="invalid_steps")
    existing = {s.step_number: s for s in campaign.steps}
    keep = set()
    for i, s in enumerate(steps, start=1):
        step = existing.get(i)
        if not step:
            step = SequenceStep(workspace_id=campaign.workspace_id, campaign_id=campaign.id, step_number=i)
            db.add(step)
            campaign.steps.append(step)
        step.delay_days = 0 if i == 1 else max(1, int(s.get("delay_days", 3)))
        step.angle = (s.get("angle") or "")[:1000]
        keep.add(i)
    for n, step in existing.items():
        if n not in keep:
            campaign.steps.remove(step)
            db.delete(step)
    db.flush()


def enroll_contacts(db: Session, ctx, campaign: Campaign, contact_ids: list[uuid.UUID]) -> dict:
    if campaign.status in (CampaignStatus.completed.value, CampaignStatus.archived.value):
        raise AppError("Campaign is closed.", code="campaign_closed")
    contacts = db.scalars(select(Contact).where(Contact.workspace_id == ctx.workspace_id, Contact.id.in_(contact_ids))).all()
    added, skipped = 0, []
    existing = set(db.scalars(select(Enrollment.contact_id).where(Enrollment.campaign_id == campaign.id)).all())
    for c in contacts:
        reason = None
        if c.id in existing:
            reason = "already enrolled"
        elif not c.email or c.email_status not in SENDABLE_EMAIL_STATUSES:
            reason = f"email {c.email_status}"
        elif is_suppressed(db, ctx.workspace_id, c.email):
            reason = "suppressed"
        elif c.status in ("unsubscribed", "bounced"):
            reason = c.status
        if reason:
            skipped.append({"contact_id": str(c.id), "name": c.full_name, "reason": reason})
            continue
        db.add(Enrollment(workspace_id=ctx.workspace_id, campaign_id=campaign.id, contact_id=c.id,
                          status=EnrollmentStatus.drafting.value))
        added += 1
    missing = len(set(contact_ids)) - len(contacts)
    if missing:
        skipped.append({"contact_id": None, "name": f"{missing} unknown contact(s)", "reason": "not found"})
    db.flush()
    return {"added": added, "skipped": skipped}


def lint_email(subject: str, body: str, step_number: int) -> list[str]:
    flags = []
    low = (subject + " " + body).lower()
    words = len(body.split())
    if step_number == 1 and not 40 <= words <= 180:
        flags.append(f"Initial email is {words} words (aim for 60-140)")
    if step_number > 1 and words > 120:
        flags.append(f"Follow-up is {words} words (aim for under 90)")
    if len(subject) > 60:
        flags.append("Subject longer than 60 characters")
    if re.search(r"\{\{|\}\}|\[(first ?name|company|name)\]|<[A-Z_]+>", body, re.I):
        flags.append("Contains a template placeholder")
    flags += [f"Cliché: '{c}'" for c in CLICHES if c in low]
    flags += [f"Spam-trigger phrase: '{s}'" for s in SPAMMY if s in low]
    if subject.isupper() and len(subject) > 4:
        flags.append("Subject is all caps")
    if len(re.findall(r"https?://", body)) > 1:
        flags.append("More than one link")
    return flags


def draft_enrollment(db: Session, enrollment: Enrollment, campaign: Campaign, workspace: Workspace) -> int:
    contact = db.get(Contact, enrollment.contact_id)
    company = contact.company
    research = latest_research(db, workspace.id, company.id) if company else None
    signals = [s for s in (research.signals if research else []) if s.get("verified")]
    steps = [{"step_number": s.step_number, "angle": s.angle} for s in campaign.steps]
    sender_name = campaign.sender_name or workspace.settings.get("sender_name") or ""
    result = run_agent(db, workspace.id, PERSONALIZATION_AGENT, PersonalizationInput(
        seller_profile=seller_summary(get_profile(db, workspace.id), workspace), sender_name=sender_name,
        contact={"first_name": contact.first_name, "full_name": contact.full_name, "title": contact.title},
        company={"name": company.name if company else None, "industry": company.industry if company else None,
                 "size": company.employee_count if company else None},
        signals=signals, steps=steps, style=campaign.writing_style,
    ), subject_type="enrollment", subject_id=enrollment.id, input_summary={"signals": len(signals)})

    sig_by_id = {s["id"]: s for s in signals}
    by_step = {e.step_number: e for e in result.output.emails}
    db.query(EmailMessage).filter(EmailMessage.enrollment_id == enrollment.id,
                                  EmailMessage.status.in_(["draft", "pending_approval", "rejected"])).delete()
    for step in campaign.steps:
        draft = by_step.get(step.step_number)
        if not draft:
            raise AppError(f"Agent returned no email for step {step.step_number}", code="draft_incomplete")
        claims, flags = [], lint_email(draft.subject, draft.body, step.step_number)
        for c in draft.personalization:
            sig = sig_by_id.get(c.signal_id)
            if sig:
                claims.append({"claim": c.claim, "signal_id": c.signal_id, "source_url": sig["source_url"], "quote": sig["quote"]})
            else:
                flags.append(f"Unsupported personalisation removed from evidence list: '{c.claim[:80]}' — check the text")
        if not signals:
            flags.append("No verified research signals: email is not personalised to the company")
        db.add(EmailMessage(
            workspace_id=workspace.id, campaign_id=campaign.id, enrollment_id=enrollment.id, contact_id=contact.id,
            step_number=step.step_number, to_email=contact.email, subject=draft.subject.strip(), body_text=draft.body.strip(),
            status=MessageStatus.pending_approval.value, generated_by_ai=True, simulated=result.simulated,
            writing_style=campaign.writing_style, personalization=claims, quality_flags=flags, agent_run_id=result.run.id,
        ))
    enrollment.status = EnrollmentStatus.pending_approval.value
    enrollment.error = None
    db.flush()
    return len(campaign.steps)


def run_drafting(db: Session, job: Job, campaign_id: uuid.UUID) -> dict:
    campaign = db.get(Campaign, campaign_id)
    workspace = db.get(Workspace, campaign.workspace_id)
    pending = db.scalars(select(Enrollment).where(Enrollment.campaign_id == campaign.id,
                                                  Enrollment.status.in_(["drafting", "failed"]))).all()
    job.total = len(pending)
    drafted, failed = 0, 0
    for enr in pending:
        try:
            with db.begin_nested():
                draft_enrollment(db, enr, campaign, workspace)
            drafted += 1
        except AppError as exc:
            enr.status, enr.error = EnrollmentStatus.failed.value, exc.message
            failed += 1
        job.progress += 1
        db.commit()
    return {"drafted": drafted, "failed": failed}


def review_message(db: Session, ctx, message_id: uuid.UUID, action: str, subject: str | None = None, body: str | None = None) -> EmailMessage:
    msg = db.scalar(select(EmailMessage).where(EmailMessage.id == message_id, EmailMessage.workspace_id == ctx.workspace_id))
    if not msg:
        raise NotFound("Message not found")
    if msg.status not in (MessageStatus.pending_approval.value, MessageStatus.approved.value, MessageStatus.rejected.value,
                          MessageStatus.draft.value):
        raise AppError("This message can no longer be changed.", code="message_locked")
    if subject is not None or body is not None:
        msg.subject = (subject if subject is not None else msg.subject).strip()[:500]
        msg.body_text = (body if body is not None else msg.body_text).strip()
        msg.quality_flags = lint_email(msg.subject, msg.body_text, msg.step_number or 1)
        if action == "edit":
            msg.status = MessageStatus.pending_approval.value
    if action == "approve":
        if re.search(r"\{\{|\}\}|\[(first ?name|company|name)\]", msg.body_text, re.I):
            raise AppError("Remove template placeholders before approving.", code="placeholder")
        msg.status, msg.approved_by, msg.approved_at = MessageStatus.approved.value, ctx.user.id, datetime.now(UTC)
    elif action == "reject":
        msg.status = MessageStatus.rejected.value
    _sync_enrollment(db, msg.enrollment_id)
    audit_ctx(db, ctx, f"message.{action}", "email_message", msg.id)
    return msg


def _sync_enrollment(db: Session, enrollment_id: uuid.UUID | None) -> None:
    """When the campaign is active and the next step is approved, the enrollment becomes sendable."""
    if not enrollment_id:
        return
    enr = db.get(Enrollment, enrollment_id)
    campaign = db.get(Campaign, enr.campaign_id)
    if enr.status != EnrollmentStatus.pending_approval.value or campaign.status != CampaignStatus.active.value:
        return
    first = db.scalar(select(EmailMessage).where(EmailMessage.enrollment_id == enr.id, EmailMessage.step_number == 1))
    if first and first.status == MessageStatus.approved.value:
        enr.status, enr.next_send_at = EnrollmentStatus.active.value, datetime.now(UTC)


def launch_readiness(db: Session, ctx, campaign: Campaign) -> dict:
    ws = ctx.workspace
    gaps = compliance_gaps(ws)
    if not (campaign.sender_email or ws.settings.get("sender_email")):
        gaps.append("Campaign sender email")
    approved_first = db.scalar(select(func.count()).select_from(EmailMessage).where(
        EmailMessage.campaign_id == campaign.id, EmailMessage.step_number == 1,
        EmailMessage.status == MessageStatus.approved.value)) or 0
    sender = campaign.sender_email or ws.settings.get("sender_email")
    if sender:
        try:
            authorize_sender(db, ws.id, sender, settings.email_transport)
        except SenderNotAuthorized as exc:
            gaps.append(exc.message)
    if not approved_first:
        gaps.append("At least one approved first email")
    if not campaign.steps:
        gaps.append("At least one sequence step")
    return {"ready": not gaps, "gaps": gaps, "approved_first_emails": approved_first,
            "requires_first_campaign_approval": ws.first_campaign_approved_at is None,
            "transport": settings.email_transport}


def launch(db: Session, ctx, campaign: Campaign, confirm_compliance: bool) -> Campaign:
    if campaign.status not in (CampaignStatus.draft.value, CampaignStatus.pending_approval.value, CampaignStatus.paused.value):
        raise AppError(f"Cannot launch a campaign that is {campaign.status}.", code="invalid_state")
    readiness = launch_readiness(db, ctx, campaign)
    if not readiness["ready"]:
        raise AppError("Campaign is not ready to launch: " + "; ".join(readiness["gaps"]), code="not_ready",
                       details={"gaps": readiness["gaps"]})
    if not confirm_compliance:
        raise AppError("Confirm you have a lawful basis to email these contacts and will honour opt-outs.",
                       code="compliance_confirmation_required")
    ws = ctx.workspace
    if not ctx.has_role(Role.admin):
        # Members can prepare campaigns; an admin/owner must approve launch.
        campaign.status = CampaignStatus.pending_approval.value
        audit_ctx(db, ctx, "campaign.submitted_for_approval", "campaign", campaign.id)
        return campaign
    if ws.first_campaign_approved_at is None:
        ws.first_campaign_approved_at, ws.first_campaign_approved_by = datetime.now(UTC), ctx.user.id
        audit_ctx(db, ctx, "workspace.first_campaign_approved", "campaign", campaign.id)
    campaign.status = CampaignStatus.active.value
    campaign.approved_by, campaign.approved_at = ctx.user.id, datetime.now(UTC)
    campaign.launched_at = campaign.launched_at or datetime.now(UTC)
    campaign.sender_email = campaign.sender_email or ws.settings.get("sender_email")
    campaign.sender_name = campaign.sender_name or ws.settings.get("sender_name")
    campaign.reply_to = campaign.reply_to or ws.settings.get("reply_to") or None
    for enr in db.scalars(select(Enrollment).where(Enrollment.campaign_id == campaign.id,
                                                   Enrollment.status == EnrollmentStatus.pending_approval.value)).all():
        _sync_enrollment(db, enr.id)
    audit_ctx(db, ctx, "campaign.launched", "campaign", campaign.id)
    return campaign


def set_paused(db: Session, ctx, campaign: Campaign, paused: bool) -> Campaign:
    if paused and campaign.status == CampaignStatus.active.value:
        campaign.status = CampaignStatus.paused.value
    elif not paused and campaign.status == CampaignStatus.paused.value:
        ctx.require(Role.admin)
        campaign.status = CampaignStatus.active.value
    else:
        raise AppError(f"Campaign is {campaign.status}.", code="invalid_state")
    audit_ctx(db, ctx, "campaign.paused" if paused else "campaign.resumed", "campaign", campaign.id)
    return campaign


# ======================================== Dispatcher ==========================================

def next_window_start(campaign: Campaign, after: datetime) -> datetime:
    """Earliest time >= `after` inside the campaign's local send window and send days."""
    tz = ZoneInfo(campaign.timezone or "UTC")
    local = after.astimezone(tz)
    days = set(campaign.send_days or [0, 1, 2, 3, 4])
    for i in range(8):
        day = (local + timedelta(days=i)).date()
        if day.weekday() not in days:
            continue
        midnight = datetime(day.year, day.month, day.day, tzinfo=tz)
        start = midnight + timedelta(hours=campaign.send_window_start)
        end = midnight + timedelta(hours=campaign.send_window_end)
        if local < end:
            return max(start, local).astimezone(UTC)
    return (local + timedelta(days=1)).astimezone(UTC)


def _sent_today(db: Session, *, campaign_id=None, workspace_id=None) -> int:
    since = datetime.now(UTC) - timedelta(hours=24)
    q = select(func.count()).select_from(EmailMessage).where(EmailMessage.sent_at >= since, EmailMessage.campaign_id.isnot(None))
    q = q.where(EmailMessage.campaign_id == campaign_id) if campaign_id else q.where(EmailMessage.workspace_id == workspace_id)
    return db.scalar(q) or 0


SENDER_BLOCKED_RETRY = timedelta(hours=1)  # re-check a blocked sender hourly; nothing is sent meanwhile
SEND_LEASE = timedelta(minutes=15)  # an enrollment mid-send is invisible to other dispatchers for this long


def _due(now: datetime):
    return (Enrollment.status == EnrollmentStatus.active.value, Enrollment.next_send_at <= now,
            Campaign.status == CampaignStatus.active.value)


def dispatch_due(db: Session, now: datetime | None = None, batch: int = 100) -> dict:
    """Send due emails. Each enrollment is claimed, processed and committed in its own transaction, so a failure
    or crash part-way through never rolls back (and later repeats) sends that already reached the provider."""
    now = now or datetime.now(UTC)
    ids = db.scalars(select(Enrollment.id).join(Campaign, Campaign.id == Enrollment.campaign_id)
                     .where(*_due(now)).order_by(Enrollment.next_send_at).limit(batch)).all()
    db.rollback()
    stats = {"considered": 0, "sent": 0, "deferred": 0, "stopped": 0, "failed": 0}
    transport = get_transport()
    for enr_id in ids:
        row = db.execute(
            select(Enrollment, Campaign).join(Campaign, Campaign.id == Enrollment.campaign_id)
            .where(Enrollment.id == enr_id, *_due(now))
            .with_for_update(of=Enrollment, skip_locked=True)
        ).first()
        if not row:  # claimed by another dispatcher, or no longer due
            db.rollback()
            continue
        stats["considered"] += 1
        enr, campaign = row
        try:
            outcome = _process_enrollment(db, enr, campaign, transport, now)
            db.commit()
        except Exception:  # noqa: BLE001 - one bad enrollment must not stop (or undo) the rest
            db.rollback()
            log.exception("dispatch_enrollment_failed", enrollment_id=str(enr_id))
            outcome = "failed"
        stats[outcome] += 1
    return stats


def _process_enrollment(db: Session, enr: Enrollment, campaign: Campaign, transport, now: datetime) -> str:
    ws = db.get(Workspace, enr.workspace_id)
    contact = db.get(Contact, enr.contact_id)
    step_no = enr.current_step + 1
    msg = db.scalar(select(EmailMessage).where(EmailMessage.enrollment_id == enr.id, EmailMessage.step_number == step_no))

    if contact.status in ("unsubscribed", "bounced", "replied", "interested", "meeting", "opportunity", "customer") and step_no > 1 \
            and campaign.stop_on_reply:
        enr.status, enr.next_send_at = EnrollmentStatus.stopped.value, None
        return "stopped"
    if is_suppressed(db, ws.id, contact.email):
        enr.status, enr.next_send_at = EnrollmentStatus.unsubscribed.value, None
        return "stopped"
    if not msg:
        enr.status, enr.next_send_at = EnrollmentStatus.completed.value, None
        return "stopped"
    if msg.status == MessageStatus.sending.value:
        # A previous attempt may have reached the provider; never send again blindly. reconcile_stuck resolves it.
        enr.next_send_at = now + SEND_LEASE
        return "deferred"
    if msg.status != MessageStatus.approved.value:
        enr.status = EnrollmentStatus.pending_approval.value  # waits for a human to approve the next step
        return "deferred"

    window = next_window_start(campaign, now)
    if window > now + timedelta(minutes=1):
        enr.next_send_at = window
        return "deferred"
    if _sent_today(db, campaign_id=campaign.id) >= campaign.daily_limit or \
            _sent_today(db, workspace_id=ws.id) >= int(ws.settings.get("daily_send_limit", 50)):
        enr.next_send_at = next_window_start(campaign, now + timedelta(hours=12))
        return "deferred"
    try:
        usage.check_quota(db, ws.organization_id, "emails_sent", 1)
    except AppError as exc:
        enr.next_send_at = now + timedelta(hours=6)
        enr.error = exc.message
        return "deferred"
    if transport.real and (contact.is_demo or (contact.email or "").endswith(".example")):
        msg.status, msg.error = MessageStatus.failed.value, "Demo contacts cannot be sent through a real email transport"
        enr.status, enr.error = EnrollmentStatus.failed.value, msg.error
        return "failed"
    # Re-checked from the database immediately before every send: the From domain must belong to THIS workspace,
    # be verified with this transport and not be suspended. Domains can fail or be suspended mid-campaign.
    try:
        authorize_sender(db, ws.id, campaign.sender_email or ws.settings.get("sender_email"), transport.name)
    except SenderNotAuthorized as exc:
        log.warning("send_blocked_sender", enrollment_id=str(enr.id), reason=exc.message)
        enr.next_send_at, enr.error = now + SENDER_BLOCKED_RETRY, exc.message
        return "deferred"

    return _send(db, ws, campaign, enr, contact, msg, transport, now)


def build_outbound(ws: Workspace, campaign: Campaign | None, msg: EmailMessage, previous: EmailMessage | None) -> OutboundEmail:
    from_email = (campaign.sender_email if campaign else None) or ws.settings.get("sender_email")
    from_name = (campaign.sender_name if campaign else None) or ws.settings.get("sender_name") or ""
    unsub = unsubscribe_url(ws.id, msg.to_email)
    headers = {
        "Message-ID": msg.message_id_header,
        "List-Unsubscribe": f"<{unsub}>" + (f", <mailto:{from_email}?subject=unsubscribe>" if from_email else ""),
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }
    if previous and previous.message_id_header:
        headers["In-Reply-To"] = previous.message_id_header
        headers["References"] = previous.message_id_header
    body = msg.body_text + footer(ws).replace("{unsubscribe_url}", unsub)
    return OutboundEmail(to=msg.to_email, from_email=from_email, from_name=from_name, subject=msg.subject, text=body,
                         reply_to=(campaign.reply_to if campaign else None) or ws.settings.get("reply_to") or None,
                         headers=headers, idempotency_key=msg.idempotency_key)


def _send(db: Session, ws, campaign, enr, contact, msg, transport, now) -> str:
    previous = None
    if msg.step_number and msg.step_number > 1:
        previous = db.scalar(select(EmailMessage).where(EmailMessage.enrollment_id == enr.id,
                                                        EmailMessage.step_number == msg.step_number - 1))
        if previous and previous.subject and not msg.subject.lower().startswith("re:"):
            msg.subject = f"Re: {previous.subject}"
    msg.message_id_header = msg.message_id_header or f"<{uuid.uuid4().hex}@{settings.message_id_domain}>"
    msg.status, msg.attempts = MessageStatus.sending.value, msg.attempts + 1
    msg.from_email = campaign.sender_email or ws.settings.get("sender_email") or ""
    msg.transport = transport.name  # which transport the attempt went to; needed to recover a crashed send safely
    enr.next_send_at = now + SEND_LEASE
    # Commit the in-flight state BEFORE calling the provider: if we crash after the provider accepts the email, the
    # message stays 'sending' (never silently retried) instead of rolling back to 'approved' and being sent twice.
    db.commit()
    try:
        result = transport.send(build_outbound(ws, campaign, msg, previous))
    except TransportError as exc:
        log.warning("send_failed", message_id=str(msg.id), error=str(exc), permanent=exc.permanent)
        from app.services.monitoring import record_provider_failure

        record_provider_failure(transport.name, "send", exc.kind)
        if exc.permanent or msg.attempts >= 5:
            msg.status, msg.error = MessageStatus.failed.value, str(exc)[:500]
            db.add(EmailEvent(workspace_id=ws.id, message_id=msg.id, type="failed", provider=transport.name,
                              occurred_at=now, payload={"error": str(exc)[:500]}))
            enr.status, enr.error = EnrollmentStatus.failed.value, str(exc)[:500]
            return "failed"
        msg.status = MessageStatus.approved.value
        enr.next_send_at = now + timedelta(minutes=10 * msg.attempts)
        return "deferred"

    enr.error = None
    msg.status, msg.sent_at, msg.transport = MessageStatus.sent.value, now, result.transport
    msg.provider_message_id = result.provider_message_id
    msg.simulated = msg.simulated or result.simulated
    db.add(EmailEvent(workspace_id=ws.id, message_id=msg.id, type="sent", provider=result.transport, occurred_at=now,
                      simulated=result.simulated))
    if result.simulated:
        # The dev sink "delivers" instantly. Flagged simulated so analytics never mix it with real data.
        msg.status = MessageStatus.delivered.value
        db.add(EmailEvent(workspace_id=ws.id, message_id=msg.id, type="delivered", provider=result.transport,
                          occurred_at=now, simulated=True))
    usage.record_usage(db, ws.organization_id, "emails_sent", 1, ws.id, ref=str(msg.id))
    enr.current_step = msg.step_number
    nxt = next((s for s in campaign.steps if s.step_number == msg.step_number + 1), None)
    if nxt:
        enr.next_send_at = now + timedelta(days=nxt.delay_days)
    else:
        enr.status, enr.next_send_at = EnrollmentStatus.completed.value, None
    if contact.status in ("new", "researched", "qualified", "nurture", "disqualified"):
        contact.status = "contacted"
    conv = upsert_conversation(db, ws.id, contact.id, campaign.id, msg.subject)
    conv.last_message_at = now
    msg.conversation_id = conv.id
    return "sent"


def upsert_conversation(db: Session, workspace_id, contact_id, campaign_id, subject: str) -> Conversation:
    conv = db.scalar(select(Conversation).where(Conversation.workspace_id == workspace_id, Conversation.contact_id == contact_id,
                                                Conversation.campaign_id == campaign_id
                                                if campaign_id else Conversation.campaign_id.is_(None)))
    if not conv:
        conv = Conversation(workspace_id=workspace_id, contact_id=contact_id, campaign_id=campaign_id, subject=subject[:500])
        db.add(conv)
        db.flush()
    return conv


def campaign_stats(db: Session, campaign_id: uuid.UUID) -> dict:
    rows = db.execute(select(EmailMessage.status, func.count()).where(EmailMessage.campaign_id == campaign_id)
                      .group_by(EmailMessage.status)).all()
    by = dict(rows)
    enr = dict(db.execute(select(Enrollment.status, func.count()).where(Enrollment.campaign_id == campaign_id)
                          .group_by(Enrollment.status)).all())
    from app.models import Reply

    replies = db.scalar(select(func.count()).select_from(Reply).join(EmailMessage, EmailMessage.id == Reply.in_reply_to_message_id)
                        .where(EmailMessage.campaign_id == campaign_id)) or 0
    sent = sum(by.get(s, 0) for s in ("sent", "delivered", "bounced", "complained"))
    return {"messages": by, "enrollments": enr, "sent": sent, "delivered": by.get("delivered", 0),
            "bounced": by.get("bounced", 0), "replies": replies,
            "pending_approval": by.get("pending_approval", 0), "approved": by.get("approved", 0)}


def ensure_can_edit(ctx) -> None:
    if not ctx.has_role(Role.member):
        raise Forbidden("Viewers cannot modify campaigns.")
