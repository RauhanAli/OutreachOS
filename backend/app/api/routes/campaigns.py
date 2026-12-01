import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents.prompts import STYLE_GUIDES
from app.api.deps import WorkspaceContext, admin_ctx, get_ws, member_ctx
from app.core.db import get_db
from app.core.errors import AppError
from app.models import Campaign, Contact, EmailMessage, Enrollment
from app.models.enums import MessageStatus
from app.services import campaigns as svc
from app.services.audit import audit_ctx
from app.services.jobs import create_job, job_out
from app.services.sending_identity import ensure_sender_registered
from app.workers import tasks

router = APIRouter(prefix="/campaigns", tags=["campaigns"])


def campaign_out(db: Session, c: Campaign, with_stats: bool = True) -> dict:
    out = {"id": str(c.id), "name": c.name, "status": c.status, "icp_id": str(c.icp_id) if c.icp_id else None,
           "writing_style": c.writing_style, "sender_name": c.sender_name, "sender_email": c.sender_email,
           "reply_to": c.reply_to, "daily_limit": c.daily_limit, "timezone": c.timezone,
           "send_window_start": c.send_window_start, "send_window_end": c.send_window_end, "send_days": c.send_days,
           "stop_on_reply": c.stop_on_reply, "approved_at": c.approved_at, "launched_at": c.launched_at,
           "created_at": c.created_at,
           "steps": [{"id": str(s.id), "step_number": s.step_number, "delay_days": s.delay_days, "angle": s.angle}
                     for s in c.steps]}
    if with_stats:
        out["stats"] = svc.campaign_stats(db, c.id)
    return out


@router.get("/styles")
def styles():
    return [{"key": k, "description": v} for k, v in STYLE_GUIDES.items()]


@router.get("")
def list_campaigns(ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    rows = db.scalars(select(Campaign).where(Campaign.workspace_id == ctx.workspace_id, Campaign.status != "archived")
                      .order_by(Campaign.created_at.desc())).all()
    return [campaign_out(db, c) for c in rows]


class CampaignIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    icp_id: uuid.UUID | None = None
    writing_style: str = "consultative"
    sender_name: str | None = Field(default=None, max_length=200)
    sender_email: EmailStr | None = None
    reply_to: EmailStr | None = None
    daily_limit: int = Field(default=30, ge=1, le=500)
    timezone: str = "UTC"
    send_window_start: int = Field(default=9, ge=0, le=23)
    send_window_end: int = Field(default=17, ge=1, le=24)
    send_days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4])
    stop_on_reply: bool = True
    steps: list[dict] = Field(default_factory=lambda: [{"delay_days": 0, "angle": ""}, {"delay_days": 3, "angle": ""}])
    ai_plan_steps: int | None = Field(default=None, ge=1, le=5)

    @field_validator("writing_style")
    @classmethod
    def _style(cls, v):
        if v not in STYLE_GUIDES:
            raise ValueError(f"Style must be one of {list(STYLE_GUIDES)}")
        return v

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v):
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("Unknown timezone") from exc
        return v

    @field_validator("send_days")
    @classmethod
    def _days(cls, v):
        if not v or any(d not in range(7) for d in v):
            raise ValueError("send_days must be weekday numbers 0 (Mon) - 6 (Sun)")
        return sorted(set(v))


@router.post("", status_code=201)
def create_campaign(body: CampaignIn, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    if body.send_window_end <= body.send_window_start:
        raise AppError("Send window end must be after start.", code="invalid_window")
    if body.icp_id:
        from app.services.business import get_icp

        get_icp(db, ctx, body.icp_id)
    data = body.model_dump(exclude={"steps", "ai_plan_steps"})
    for k in ("sender_email", "reply_to"):
        data[k] = str(data[k]) if data[k] else None
    data["sender_name"] = data["sender_name"] or ""
    data["sender_email"] = data["sender_email"] or ""
    ensure_sender_registered(db, ctx.workspace_id, data["sender_email"])
    c = Campaign(workspace_id=ctx.workspace_id, created_by=ctx.user.id, status="draft", **data)
    db.add(c)
    db.flush()
    svc.set_steps(db, c, body.steps)
    job = None
    if body.ai_plan_steps:
        job = create_job(db, ctx, "plan_campaign", "campaign", c.id)
    audit_ctx(db, ctx, "campaign.created", "campaign", c.id)
    db.commit()
    if job:
        tasks.plan_campaign.delay(str(job.id), str(c.id), body.ai_plan_steps)
    return {**campaign_out(db, c), "job": job_out(job) if job else None}


@router.get("/{campaign_id}")
def get_campaign(campaign_id: uuid.UUID, ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    c = svc.get_campaign(db, ctx, campaign_id)
    return {**campaign_out(db, c), "readiness": svc.launch_readiness(db, ctx, c)}


class CampaignPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    writing_style: str | None = None
    sender_name: str | None = Field(default=None, max_length=200)
    sender_email: EmailStr | None = None
    reply_to: EmailStr | None = None
    daily_limit: int | None = Field(default=None, ge=1, le=500)
    send_window_start: int | None = Field(default=None, ge=0, le=23)
    send_window_end: int | None = Field(default=None, ge=1, le=24)
    send_days: list[int] | None = None
    stop_on_reply: bool | None = None
    steps: list[dict] | None = None


@router.patch("/{campaign_id}")
def update_campaign(campaign_id: uuid.UUID, body: CampaignPatch, ctx: WorkspaceContext = Depends(member_ctx),
                    db: Session = Depends(get_db)):
    c = svc.get_campaign(db, ctx, campaign_id)
    data = body.model_dump(exclude_unset=True)
    if "writing_style" in data and data["writing_style"] not in STYLE_GUIDES:
        raise AppError("Unknown writing style", code="invalid_style")
    steps = data.pop("steps", None)
    if data.get("sender_email"):
        ensure_sender_registered(db, ctx.workspace_id, str(data["sender_email"]))
    for k, v in data.items():
        setattr(c, k, str(v) if k in ("sender_email", "reply_to") and v else v)
    if c.send_window_end <= c.send_window_start:
        raise AppError("Send window end must be after start.", code="invalid_window")
    if steps is not None:
        svc.set_steps(db, c, steps)
    db.commit()
    return campaign_out(db, c)


class EnrollIn(BaseModel):
    contact_ids: list[uuid.UUID] = Field(min_length=1, max_length=1000)


@router.post("/{campaign_id}/enroll")
def enroll(campaign_id: uuid.UUID, body: EnrollIn, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    c = svc.get_campaign(db, ctx, campaign_id)
    result = svc.enroll_contacts(db, ctx, c, body.contact_ids)
    db.commit()
    return result


@router.post("/{campaign_id}/draft", status_code=202)
def draft(campaign_id: uuid.UUID, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    c = svc.get_campaign(db, ctx, campaign_id)
    pending = db.scalar(select(func.count()).select_from(Enrollment).where(
        Enrollment.campaign_id == c.id, Enrollment.status.in_(["drafting", "failed"])))
    if not pending:
        raise AppError("No contacts are waiting for drafts. Enroll contacts first.", code="nothing_to_draft")
    job = create_job(db, ctx, "draft_campaign", "campaign", c.id, total=pending)
    db.commit()
    tasks.draft_campaign.delay(str(job.id), str(c.id))
    return {"job": job_out(job)}


@router.get("/{campaign_id}/enrollments")
def enrollments(campaign_id: uuid.UUID, ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    c = svc.get_campaign(db, ctx, campaign_id)
    rows = db.execute(select(Enrollment, Contact).join(Contact, Contact.id == Enrollment.contact_id)
                      .where(Enrollment.campaign_id == c.id).order_by(Enrollment.created_at)).all()
    return [{"id": str(e.id), "status": e.status, "current_step": e.current_step, "next_send_at": e.next_send_at,
             "error": e.error, "contact": {"id": str(ct.id), "full_name": ct.full_name, "email": ct.email,
                                           "title": ct.title, "is_demo": ct.is_demo, "latest_score": ct.latest_score}}
            for e, ct in rows]


def message_out(m: EmailMessage, contact: Contact | None = None) -> dict:
    return {"id": str(m.id), "campaign_id": str(m.campaign_id) if m.campaign_id else None,
            "enrollment_id": str(m.enrollment_id) if m.enrollment_id else None, "step_number": m.step_number,
            "to_email": m.to_email, "subject": m.subject, "body_text": m.body_text, "status": m.status,
            "generated_by_ai": m.generated_by_ai, "simulated": m.simulated, "writing_style": m.writing_style,
            "personalization": m.personalization, "quality_flags": m.quality_flags, "approved_at": m.approved_at,
            "sent_at": m.sent_at, "error": m.error,
            "contact": {"id": str(contact.id), "full_name": contact.full_name, "title": contact.title,
                        "is_demo": contact.is_demo} if contact else None}


@router.get("/{campaign_id}/messages")
def messages(campaign_id: uuid.UUID, status: str | None = None, page: int = Query(1, ge=1),
             page_size: int = Query(50, ge=1, le=200), ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    c = svc.get_campaign(db, ctx, campaign_id)
    q = select(EmailMessage, Contact).join(Contact, Contact.id == EmailMessage.contact_id).where(EmailMessage.campaign_id == c.id)
    if status:
        q = q.where(EmailMessage.status.in_(status.split(",")))
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.execute(q.order_by(Contact.full_name, EmailMessage.step_number).offset((page - 1) * page_size).limit(page_size)).all()
    return {"items": [message_out(m, ct) for m, ct in rows], "total": total}


class ReviewIn(BaseModel):
    action: str = Field(pattern="^(approve|reject|edit)$")
    subject: str | None = Field(default=None, max_length=500)
    body_text: str | None = Field(default=None, max_length=10000)


@router.post("/messages/{message_id}/review")
def review(message_id: uuid.UUID, body: ReviewIn, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    m = svc.review_message(db, ctx, message_id, body.action, body.subject, body.body_text)
    db.commit()
    return message_out(m)


class BulkApproveIn(BaseModel):
    message_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


@router.post("/{campaign_id}/messages/approve")
def bulk_approve(campaign_id: uuid.UUID, body: BulkApproveIn, ctx: WorkspaceContext = Depends(member_ctx),
                 db: Session = Depends(get_db)):
    c = svc.get_campaign(db, ctx, campaign_id)
    ids = db.scalars(select(EmailMessage.id).where(EmailMessage.campaign_id == c.id, EmailMessage.id.in_(body.message_ids),
                                                   EmailMessage.status == MessageStatus.pending_approval.value)).all()
    errors = []
    for mid in ids:
        try:
            svc.review_message(db, ctx, mid, "approve")
        except AppError as exc:
            errors.append({"message_id": str(mid), "error": exc.message})
    db.commit()
    return {"approved": len(ids) - len(errors), "errors": errors}


class LaunchIn(BaseModel):
    confirm_compliance: bool = False


@router.post("/{campaign_id}/launch")
def launch(campaign_id: uuid.UUID, body: LaunchIn, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    c = svc.launch(db, ctx, svc.get_campaign(db, ctx, campaign_id), body.confirm_compliance)
    db.commit()
    return campaign_out(db, c)


@router.post("/{campaign_id}/pause")
def pause(campaign_id: uuid.UUID, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    c = svc.set_paused(db, ctx, svc.get_campaign(db, ctx, campaign_id), True)
    db.commit()
    return campaign_out(db, c)


@router.post("/{campaign_id}/resume")
def resume(campaign_id: uuid.UUID, ctx: WorkspaceContext = Depends(admin_ctx), db: Session = Depends(get_db)):
    c = svc.set_paused(db, ctx, svc.get_campaign(db, ctx, campaign_id), False)
    db.commit()
    return campaign_out(db, c)


@router.post("/{campaign_id}/archive")
def archive(campaign_id: uuid.UUID, ctx: WorkspaceContext = Depends(admin_ctx), db: Session = Depends(get_db)):
    c = svc.get_campaign(db, ctx, campaign_id)
    c.status = "archived"
    for e in db.scalars(select(Enrollment).where(Enrollment.campaign_id == c.id, Enrollment.status.in_(["active", "pending_approval", "drafting"]))):
        e.status, e.next_send_at = "stopped", None
    audit_ctx(db, ctx, "campaign.archived", "campaign", c.id)
    db.commit()
    return {"status": "archived"}
