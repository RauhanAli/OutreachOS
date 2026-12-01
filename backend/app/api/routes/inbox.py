import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import WorkspaceContext, get_ws, member_ctx
from app.core.config import settings
from app.core.db import get_db
from app.core.errors import AppError, NotFound
from app.models import Contact, Conversation, EmailMessage, Reply, SuppressionEntry
from app.services import inbox as svc
from app.services.audit import audit_ctx
from app.services.compliance import suppress
from app.workers import tasks

router = APIRouter(tags=["inbox"])


def reply_out(r: Reply, contact: Contact | None = None) -> dict:
    return {"id": str(r.id), "conversation_id": str(r.conversation_id) if r.conversation_id else None,
            "from_email": r.from_email, "subject": r.subject, "body_text": r.body_text, "received_at": r.received_at,
            "category": r.category, "confidence": r.confidence, "classification_basis": r.classification_basis,
            "classification_reasoning": r.classification_reasoning, "suggested_response": r.suggested_response,
            "response_status": r.response_status, "requires_review": r.requires_review, "review_reason": r.review_reason,
            "follow_up_date": r.follow_up_date, "handled_at": r.handled_at, "simulated": r.simulated, "source": r.source,
            "needs_human_input": (r.extra or {}).get("needs_human_input", []),
            "contact": {"id": str(contact.id), "full_name": contact.full_name, "title": contact.title,
                        "company_name": contact.company.name if contact.company else None,
                        "status": contact.status, "is_demo": contact.is_demo} if contact else None}


@router.get("/inbox")
def list_replies(category: str | None = None, needs_review: bool | None = None, page: int = Query(1, ge=1),
                 page_size: int = Query(30, ge=1, le=100), ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    q = select(Reply, Contact).outerjoin(Contact, Contact.id == Reply.contact_id).where(Reply.workspace_id == ctx.workspace_id)
    if category:
        q = q.where(Reply.category.in_(category.split(",")))
    if needs_review:
        q = q.where(Reply.requires_review.is_(True), Reply.handled_at.is_(None))
    elif needs_review is False:
        q = q.where((Reply.requires_review.is_(False)) | (Reply.handled_at.isnot(None)))
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.execute(q.order_by(Reply.received_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    counts = dict(db.execute(select(Reply.category, func.count()).where(Reply.workspace_id == ctx.workspace_id)
                             .group_by(Reply.category)).all())
    review = db.scalar(select(func.count()).select_from(Reply).where(Reply.workspace_id == ctx.workspace_id,
                                                                     Reply.requires_review.is_(True), Reply.handled_at.is_(None)))
    return {"items": [reply_out(r, c) for r, c in rows], "total": total,
            "counts": {k or "unclassified": v for k, v in counts.items()}, "needs_review": review}


@router.get("/inbox/{reply_id}")
def get_reply(reply_id: uuid.UUID, ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    r = svc.get_reply(db, ctx, reply_id)
    contact = db.get(Contact, r.contact_id) if r.contact_id else None
    thread = []
    if r.conversation_id:
        conv = db.get(Conversation, r.conversation_id)
        conv.unread = False
        msgs = db.scalars(select(EmailMessage).where(EmailMessage.conversation_id == conv.id, EmailMessage.sent_at.isnot(None))).all()
        reps = db.scalars(select(Reply).where(Reply.conversation_id == conv.id)).all()
        thread = sorted([{"direction": "out", "at": m.sent_at, "subject": m.subject, "body": m.body_text} for m in msgs]
                        + [{"direction": "in", "at": x.received_at, "subject": x.subject, "body": x.body_text, "id": str(x.id)}
                           for x in reps], key=lambda t: t["at"])
        db.commit()
    return {**reply_out(r, contact), "thread": thread}


class RespondIn(BaseModel):
    body: str = Field(min_length=1, max_length=10000)


@router.post("/inbox/{reply_id}/respond")
def respond(reply_id: uuid.UUID, body: RespondIn, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    r = svc.get_reply(db, ctx, reply_id)
    if r.response_status == "sent":
        raise AppError("A response has already been sent for this reply.", code="already_sent")
    msg = svc.send_response(db, ctx.workspace, r, body.body, actor_id=ctx.user.id)
    r.requires_review = False
    audit_ctx(db, ctx, "reply.responded", "reply", r.id)
    db.commit()
    return {"message_id": str(msg.id), "status": msg.status, "simulated": msg.simulated}


@router.post("/inbox/{reply_id}/dismiss")
def dismiss(reply_id: uuid.UUID, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    r = svc.get_reply(db, ctx, reply_id)
    r.response_status = "dismissed" if r.response_status != "sent" else r.response_status
    r.requires_review, r.handled_at, r.handled_by = False, datetime.now(UTC), ctx.user.id
    db.commit()
    return reply_out(r)


class ReclassifyIn(BaseModel):
    category: str


@router.post("/inbox/{reply_id}/classify")
def reclassify(reply_id: uuid.UUID, body: ReclassifyIn, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    r = svc.reclassify(db, ctx, svc.get_reply(db, ctx, reply_id), body.category)
    audit_ctx(db, ctx, "reply.reclassified", "reply", r.id, category=body.category)
    db.commit()
    return reply_out(r)


class SimulateReplyIn(BaseModel):
    message_id: uuid.UUID
    body: str = Field(min_length=1, max_length=5000)
    subject: str | None = None
    auto_reply: bool = False


@router.post("/inbox/simulate", status_code=201)
def simulate_reply(body: SimulateReplyIn, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    """DEVELOPMENT ONLY: inject a reply to a sent message to exercise the reply pipeline. Stored as simulated."""
    if not settings.is_dev:
        raise NotFound("Not found")
    msg = db.scalar(select(EmailMessage).where(EmailMessage.id == body.message_id, EmailMessage.workspace_id == ctx.workspace_id,
                                               EmailMessage.sent_at.isnot(None)))
    if not msg:
        raise NotFound("Sent message not found")
    reply = svc.ingest(db, svc.InboundEmail(
        from_email=msg.to_email, subject=body.subject or f"Re: {msg.subject}", text=body.body,
        message_id=f"<sim-{uuid.uuid4().hex}@simulated.local>", in_reply_to=msg.message_id_header,
        headers={"Auto-Submitted": "auto-replied"} if body.auto_reply else {}, source="simulated", simulated=True,
    ), workspace_id=ctx.workspace_id)
    db.commit()
    tasks.process_reply.delay(str(reply.id))
    db.refresh(reply)
    return reply_out(reply, db.get(Contact, reply.contact_id) if reply.contact_id else None)


# --- Suppression list --------------------------------------------------------------------------

@router.get("/suppressions")
def list_suppressions(q: str | None = None, ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    query = select(SuppressionEntry).where(SuppressionEntry.workspace_id == ctx.workspace_id)
    if q:
        query = query.where(SuppressionEntry.email.ilike(f"%{q}%"))
    rows = db.scalars(query.order_by(SuppressionEntry.created_at.desc()).limit(500)).all()
    return [{"id": str(s.id), "email": s.email, "reason": s.reason, "source": s.source, "created_at": s.created_at} for s in rows]


class SuppressIn(BaseModel):
    emails: list[str] = Field(min_length=1, max_length=5000)
    note: str | None = Field(default=None, max_length=300)


@router.post("/suppressions", status_code=201)
def add_suppressions(body: SuppressIn, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    added = 0
    for e in body.emails:
        e = e.strip().lower()
        if "@" in e and suppress(db, ctx.workspace_id, e, "manual", source=f"user:{ctx.user.email}", note=body.note):
            added += 1
    audit_ctx(db, ctx, "suppression.added", count=added)
    db.commit()
    return {"added": added}
