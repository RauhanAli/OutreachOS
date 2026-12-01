import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import WorkspaceContext, get_ws, member_ctx
from app.core.db import get_db
from app.core.errors import AppError, NotFound
from app.models import Company, Contact, Note, Opportunity, Task
from app.models.enums import OpportunityStage
from app.services.audit import audit_ctx

router = APIRouter(tags=["pipeline"])


def opp_out(o: Opportunity, contact: Contact | None = None, company: Company | None = None) -> dict:
    return {"id": str(o.id), "title": o.title, "stage": o.stage, "value_cents": o.value_cents, "currency": o.currency,
            "meeting_at": o.meeting_at, "meeting_status": o.meeting_status, "meeting_link": o.meeting_link,
            "closed_at": o.closed_at, "lost_reason": o.lost_reason, "created_at": o.created_at, "updated_at": o.updated_at,
            "campaign_id": str(o.campaign_id) if o.campaign_id else None,
            "source_reply_id": str(o.source_reply_id) if o.source_reply_id else None,
            "contact": {"id": str(contact.id), "full_name": contact.full_name, "title": contact.title, "email": contact.email,
                        "is_demo": contact.is_demo} if contact else None,
            "company": {"id": str(company.id), "name": company.name} if company else None}


@router.get("/opportunities")
def list_opps(ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    rows = db.execute(select(Opportunity, Contact, Company).join(Contact, Contact.id == Opportunity.contact_id)
                      .outerjoin(Company, Company.id == Opportunity.company_id)
                      .where(Opportunity.workspace_id == ctx.workspace_id).order_by(Opportunity.updated_at.desc())).all()
    return {"stages": [s.value for s in OpportunityStage], "items": [opp_out(o, c, co) for o, c, co in rows]}


class OppIn(BaseModel):
    contact_id: uuid.UUID
    title: str | None = Field(default=None, max_length=300)
    stage: OpportunityStage = OpportunityStage.new
    value_cents: int | None = Field(default=None, ge=0)


@router.post("/opportunities", status_code=201)
def create_opp(body: OppIn, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    c = db.scalar(select(Contact).where(Contact.id == body.contact_id, Contact.workspace_id == ctx.workspace_id))
    if not c:
        raise NotFound("Contact not found")
    o = Opportunity(workspace_id=ctx.workspace_id, contact_id=c.id, company_id=c.company_id, stage=body.stage.value,
                    title=body.title or f"{c.company.name if c.company else c.full_name} — {c.full_name}",
                    value_cents=body.value_cents, owner_user_id=ctx.user.id)
    db.add(o)
    if c.status not in ("customer",):
        c.status = "opportunity"
    db.commit()
    return opp_out(o, c, c.company)


class OppPatch(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    stage: OpportunityStage | None = None
    value_cents: int | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    meeting_at: datetime | None = None
    meeting_status: str | None = Field(default=None, pattern="^(requested|scheduled|held|no_show|cancelled)$")
    meeting_link: str | None = Field(default=None, max_length=500)
    lost_reason: str | None = Field(default=None, max_length=1000)


@router.patch("/opportunities/{opp_id}")
def update_opp(opp_id: uuid.UUID, body: OppPatch, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    o = db.scalar(select(Opportunity).where(Opportunity.id == opp_id, Opportunity.workspace_id == ctx.workspace_id))
    if not o:
        raise NotFound("Opportunity not found")
    data = body.model_dump(exclude_unset=True)
    if "stage" in data and data["stage"]:
        data["stage"] = data["stage"].value
        if data["stage"] in ("won", "lost"):
            o.closed_at = datetime.now(UTC)
        else:
            o.closed_at = None
        contact = db.get(Contact, o.contact_id)
        if data["stage"] == "won":
            contact.status = "customer"
        elif data["stage"] == "meeting_scheduled":
            contact.status = "meeting"
    if data.get("meeting_at") and not data.get("meeting_status") and not o.meeting_status:
        data["meeting_status"] = "scheduled"
    for k, v in data.items():
        setattr(o, k, v)
    audit_ctx(db, ctx, "opportunity.updated", "opportunity", o.id, fields=sorted(data))
    db.commit()
    return opp_out(o, db.get(Contact, o.contact_id), db.get(Company, o.company_id) if o.company_id else None)


class NoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=10000)
    contact_id: uuid.UUID | None = None
    opportunity_id: uuid.UUID | None = None


def _check_refs(db, ctx, contact_id, opportunity_id):
    if not contact_id and not opportunity_id:
        raise AppError("Attach to a contact or an opportunity.", code="no_parent")
    if contact_id and not db.scalar(select(Contact.id).where(Contact.id == contact_id, Contact.workspace_id == ctx.workspace_id)):
        raise NotFound("Contact not found")
    if opportunity_id and not db.scalar(select(Opportunity.id).where(Opportunity.id == opportunity_id,
                                                                     Opportunity.workspace_id == ctx.workspace_id)):
        raise NotFound("Opportunity not found")


@router.post("/notes", status_code=201)
def add_note(body: NoteIn, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    _check_refs(db, ctx, body.contact_id, body.opportunity_id)
    n = Note(workspace_id=ctx.workspace_id, contact_id=body.contact_id, opportunity_id=body.opportunity_id,
             author_id=ctx.user.id, body=body.body)
    db.add(n)
    db.commit()
    return {"id": str(n.id), "body": n.body, "created_at": n.created_at}


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    due_at: datetime | None = None
    kind: str = Field(default="todo", pattern="^(todo|follow_up|call|meeting)$")
    contact_id: uuid.UUID | None = None
    opportunity_id: uuid.UUID | None = None


def task_out(t: Task, contact: Contact | None = None) -> dict:
    return {"id": str(t.id), "title": t.title, "kind": t.kind, "due_at": t.due_at, "completed_at": t.completed_at,
            "contact_id": str(t.contact_id) if t.contact_id else None,
            "contact_name": contact.full_name if contact else None, "created_at": t.created_at}


@router.get("/tasks")
def list_tasks(include_done: bool = False, ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    q = select(Task, Contact).outerjoin(Contact, Contact.id == Task.contact_id).where(Task.workspace_id == ctx.workspace_id)
    if not include_done:
        q = q.where(Task.completed_at.is_(None))
    rows = db.execute(q.order_by(Task.due_at.asc().nulls_last()).limit(300)).all()
    return [task_out(t, c) for t, c in rows]


@router.post("/tasks", status_code=201)
def add_task(body: TaskIn, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    if body.contact_id or body.opportunity_id:
        _check_refs(db, ctx, body.contact_id, body.opportunity_id)
    t = Task(workspace_id=ctx.workspace_id, created_by=ctx.user.id, assignee_id=ctx.user.id, **body.model_dump())
    db.add(t)
    db.commit()
    return task_out(t)


@router.post("/tasks/{task_id}/toggle")
def toggle_task(task_id: uuid.UUID, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    t = db.scalar(select(Task).where(Task.id == task_id, Task.workspace_id == ctx.workspace_id))
    if not t:
        raise NotFound("Task not found")
    t.completed_at = None if t.completed_at else datetime.now(UTC)
    db.commit()
    return task_out(t)
