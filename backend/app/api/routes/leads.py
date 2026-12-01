import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import WorkspaceContext, admin_ctx, get_ws, member_ctx
from app.core.db import get_db
from app.core.errors import AppError, NotFound
from app.integrations.leads.registry import available_providers, get_provider
from app.models import (
    Company,
    CompanyResearch,
    Contact,
    DiscoveryRun,
    EmailMessage,
    LeadScore,
    Note,
    Opportunity,
    Reply,
    Task,
)
from app.services.audit import audit_ctx
from app.services.business import get_icp
from app.services.data_rights import erase_contact
from app.services.jobs import create_job, job_out
from app.services.usage import remaining
from app.workers import tasks

router = APIRouter(tags=["leads"])

LEAD_STATUSES = {"new", "researched", "qualified", "nurture", "disqualified", "contacted", "replied", "interested",
                 "meeting", "opportunity", "customer", "unsubscribed", "bounced"}


# --- Discovery ---------------------------------------------------------------------------------

@router.get("/discovery/providers")
def providers(ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    return {"providers": available_providers(db, ctx.workspace_id),
            "remaining_leads_this_month": remaining(db, ctx.organization_id, "leads_discovered")}


class DiscoverIn(BaseModel):
    icp_id: uuid.UUID
    provider: str = "apollo"
    max_contacts: int = Field(default=25, ge=1, le=200)
    overrides: dict = Field(default_factory=dict)


@router.post("/discovery/runs", status_code=202)
def start_discovery(body: DiscoverIn, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    icp = get_icp(db, ctx, body.icp_id)
    if icp.status != "approved":
        raise AppError("Approve the ICP before discovering leads.", code="icp_not_approved")
    get_provider(db, ctx.workspace_id, body.provider)  # fail fast if not configured
    allowed = {"industries", "company_sizes", "countries", "job_titles", "seniorities", "keywords"}
    filters = {k: v for k, v in body.overrides.items() if k in allowed and isinstance(v, list)}
    run = DiscoveryRun(workspace_id=ctx.workspace_id, icp_id=icp.id, provider=body.provider,
                       filters={**filters, "max_contacts": body.max_contacts}, status="queued", created_by=ctx.user.id,
                       is_demo=body.provider == "demo")
    db.add(run)
    db.flush()
    job = create_job(db, ctx, "discover_leads", "discovery_run", run.id)
    audit_ctx(db, ctx, "discovery.started", "discovery_run", run.id, provider=body.provider)
    db.commit()
    tasks.discover_leads.delay(str(job.id), str(run.id))
    return {"job": job_out(job), "run_id": str(run.id)}


@router.get("/discovery/runs")
def list_runs(ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    rows = db.scalars(select(DiscoveryRun).where(DiscoveryRun.workspace_id == ctx.workspace_id)
                      .order_by(DiscoveryRun.created_at.desc()).limit(50)).all()
    return [{"id": str(r.id), "icp_id": str(r.icp_id) if r.icp_id else None, "provider": r.provider, "status": r.status,
             "contacts_found": r.contacts_found, "contacts_created": r.contacts_created,
             "companies_created": r.companies_created, "duplicates_skipped": r.duplicates_skipped, "is_demo": r.is_demo,
             "error": r.error, "created_at": r.created_at, "finished_at": r.finished_at} for r in rows]


# --- Companies ---------------------------------------------------------------------------------

def company_out(c: Company, contacts: int | None = None, research: CompanyResearch | None = None) -> dict:
    return {"id": str(c.id), "name": c.name, "domain": c.domain, "website": c.website, "description": c.description,
            "industry": c.industry, "employee_count": c.employee_count, "country": c.country, "city": c.city,
            "annual_revenue_usd": c.annual_revenue_usd, "linkedin_url": c.linkedin_url, "provenance": c.provenance,
            "is_demo": c.is_demo, "contacts_count": contacts, "created_at": c.created_at,
            "research": research_out(research) if research else None}


def research_out(r: CompanyResearch) -> dict:
    return {"id": str(r.id), "status": r.status, "summary": r.summary, "what_they_do": r.what_they_do, "signals": r.signals,
            "need_hypotheses": r.need_hypotheses, "sources": r.sources, "confidence": r.confidence,
            "discarded_signals": r.discarded_signals, "simulated": r.simulated, "error": r.error, "created_at": r.created_at}


@router.get("/companies")
def list_companies(q: str | None = None, page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100),
                   ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    base = select(Company).where(Company.workspace_id == ctx.workspace_id)
    if q:
        base = base.where(or_(Company.name.ilike(f"%{q}%"), Company.domain.ilike(f"%{q}%")))
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    rows = db.scalars(base.order_by(Company.created_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    ids = [c.id for c in rows]
    counts = dict(db.execute(select(Contact.company_id, func.count()).where(Contact.company_id.in_(ids))
                             .group_by(Contact.company_id)).all()) if ids else {}
    researched = dict(db.execute(select(CompanyResearch.company_id, func.max(CompanyResearch.created_at))
                                 .where(CompanyResearch.company_id.in_(ids), CompanyResearch.status == "succeeded")
                                 .group_by(CompanyResearch.company_id)).all()) if ids else {}
    items = []
    for c in rows:
        d = company_out(c, counts.get(c.id, 0))
        d["researched_at"] = researched.get(c.id)
        items.append(d)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def _company(db, ctx, company_id) -> Company:
    c = db.scalar(select(Company).where(Company.id == company_id, Company.workspace_id == ctx.workspace_id))
    if not c:
        raise NotFound("Company not found")
    return c


@router.get("/companies/{company_id}")
def get_company(company_id: uuid.UUID, ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    c = _company(db, ctx, company_id)
    research = db.scalars(select(CompanyResearch).where(CompanyResearch.company_id == c.id,
                                                        CompanyResearch.workspace_id == ctx.workspace_id)
                          .order_by(CompanyResearch.created_at.desc()).limit(5)).all()
    contacts = db.scalars(select(Contact).where(Contact.company_id == c.id, Contact.workspace_id == ctx.workspace_id)).all()
    out = company_out(c, len(contacts), next((r for r in research if r.status == "succeeded"), research[0] if research else None))
    out["contacts"] = [contact_out(x) for x in contacts]
    out["research_history"] = [research_out(r) for r in research]
    return out


class ResearchIn(BaseModel):
    contact_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    company_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)
    icp_id: uuid.UUID | None = None
    force: bool = False


@router.post("/research", status_code=202)
def research_and_qualify(body: ResearchIn, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    """Research companies and qualify their contacts (prospect graph)."""
    ids = set(body.contact_ids)
    if body.company_ids:
        ids |= set(db.scalars(select(Contact.id).where(Contact.workspace_id == ctx.workspace_id,
                                                       Contact.company_id.in_(body.company_ids))).all())
    ids = set(db.scalars(select(Contact.id).where(Contact.workspace_id == ctx.workspace_id, Contact.id.in_(ids))).all())
    if not ids:
        raise AppError("Select at least one contact (companies need at least one contact).", code="nothing_selected")
    if body.icp_id:
        get_icp(db, ctx, body.icp_id)
    job = create_job(db, ctx, "research_and_qualify", total=len(ids))
    db.commit()
    tasks.process_prospects.delay(str(job.id), [str(i) for i in ids], str(body.icp_id) if body.icp_id else None, body.force)
    return {"job": job_out(job)}


@router.get("/research")
def list_research(ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db), limit: int = Query(50, ge=1, le=500)):
    rows = db.execute(select(CompanyResearch, Company.name, Company.is_demo).join(Company, Company.id == CompanyResearch.company_id)
                      .where(CompanyResearch.workspace_id == ctx.workspace_id)
                      .order_by(CompanyResearch.created_at.desc()).limit(min(limit, 200))).all()
    return [{**research_out(r), "company_id": str(r.company_id), "company_name": name, "is_demo": demo} for r, name, demo in rows]


# --- Contacts ----------------------------------------------------------------------------------

def contact_out(c: Contact, company: Company | None = None) -> dict:
    return {"id": str(c.id), "full_name": c.full_name, "first_name": c.first_name, "last_name": c.last_name,
            "title": c.title, "seniority": c.seniority, "department": c.department, "email": c.email,
            "email_status": c.email_status, "phone": c.phone, "linkedin_url": c.linkedin_url, "country": c.country,
            "city": c.city, "status": c.status, "latest_score": c.latest_score, "source_provider": c.source_provider,
            "source_fetched_at": c.source_fetched_at, "provenance": c.provenance, "is_demo": c.is_demo,
            "company_id": str(c.company_id) if c.company_id else None,
            "company_name": company.name if company else None, "created_at": c.created_at}


@router.get("/contacts")
def list_contacts(q: str | None = None, status: str | None = None, min_score: int | None = None,
                  company_id: uuid.UUID | None = None, page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=200),
                  sort: str = "created", ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    base = select(Contact).where(Contact.workspace_id == ctx.workspace_id)
    if q:
        base = base.where(or_(Contact.full_name.ilike(f"%{q}%"), Contact.email.ilike(f"%{q}%"), Contact.title.ilike(f"%{q}%")))
    if status:
        base = base.where(Contact.status.in_(status.split(",")))
    if min_score is not None:
        base = base.where(Contact.latest_score >= min_score)
    if company_id:
        base = base.where(Contact.company_id == company_id)
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    order = Contact.latest_score.desc().nulls_last() if sort == "score" else Contact.created_at.desc()
    rows = db.scalars(base.options(selectinload(Contact.company)).order_by(order)
                      .offset((page - 1) * page_size).limit(page_size)).all()
    return {"items": [contact_out(c, c.company) for c in rows], "total": total, "page": page, "page_size": page_size}


def _contact(db, ctx, contact_id) -> Contact:
    c = db.scalar(select(Contact).where(Contact.id == contact_id, Contact.workspace_id == ctx.workspace_id))
    if not c:
        raise NotFound("Contact not found")
    return c


@router.get("/contacts/{contact_id}")
def get_contact(contact_id: uuid.UUID, ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    c = _contact(db, ctx, contact_id)
    ws = ctx.workspace_id
    scores = db.scalars(select(LeadScore).where(LeadScore.contact_id == c.id, LeadScore.workspace_id == ws)
                        .order_by(LeadScore.created_at.desc()).limit(5)).all()
    messages = db.scalars(select(EmailMessage).where(EmailMessage.contact_id == c.id, EmailMessage.workspace_id == ws)
                          .order_by(EmailMessage.created_at)).all()
    replies = db.scalars(select(Reply).where(Reply.contact_id == c.id, Reply.workspace_id == ws).order_by(Reply.received_at)).all()
    notes = db.scalars(select(Note).where(Note.contact_id == c.id, Note.workspace_id == ws).order_by(Note.created_at.desc())).all()
    tasks_ = db.scalars(select(Task).where(Task.contact_id == c.id, Task.workspace_id == ws).order_by(Task.due_at)).all()
    opps = db.scalars(select(Opportunity).where(Opportunity.contact_id == c.id, Opportunity.workspace_id == ws)).all()
    timeline = sorted(
        [{"type": "email_out", "at": m.sent_at or m.created_at, "id": str(m.id), "subject": m.subject, "body": m.body_text,
          "status": m.status, "step": m.step_number, "simulated": m.simulated} for m in messages]
        + [{"type": "email_in", "at": r.received_at, "id": str(r.id), "subject": r.subject, "body": r.body_text,
            "category": r.category, "simulated": r.simulated} for r in replies],
        key=lambda x: x["at"])
    research = None
    if c.company_id:
        r = db.scalar(select(CompanyResearch).where(CompanyResearch.company_id == c.company_id, CompanyResearch.workspace_id == ws,
                                                    CompanyResearch.status == "succeeded").order_by(CompanyResearch.created_at.desc()).limit(1))
        research = research_out(r) if r else None
    return {**contact_out(c, c.company),
            "company": company_out(c.company) if c.company else None, "research": research,
            "scores": [{"id": str(s.id), "score": s.score, "status": s.status, "breakdown": s.breakdown, "reasoning": s.reasoning,
                        "evidence": s.evidence, "missing_information": s.missing_information,
                        "scoring_version": s.scoring_version, "created_at": s.created_at} for s in scores],
            "timeline": timeline,
            "notes": [{"id": str(n.id), "body": n.body, "created_at": n.created_at} for n in notes],
            "tasks": [{"id": str(t.id), "title": t.title, "due_at": t.due_at, "completed_at": t.completed_at, "kind": t.kind}
                      for t in tasks_],
            "opportunities": [{"id": str(o.id), "title": o.title, "stage": o.stage} for o in opps]}


class ContactIn(BaseModel):
    full_name: str = Field(min_length=1, max_length=250)
    title: str | None = Field(default=None, max_length=250)
    email: str | None = Field(default=None, max_length=320)
    company_name: str | None = Field(default=None, max_length=300)
    company_domain: str | None = Field(default=None, max_length=255)
    linkedin_url: str | None = Field(default=None, max_length=500)
    country: str | None = Field(default=None, max_length=100)


@router.post("/contacts", status_code=201)
def create_contact(body: ContactIn, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    """Manually added contact. Email status is 'unverified' — the user supplied it, we didn't verify it."""
    from email_validator import EmailNotValidError, validate_email

    from app.integrations.leads.base import CompanyRecord, ContactRecord
    from app.services.discovery import upsert_company, upsert_contact

    email = None
    if body.email:
        try:
            email = validate_email(body.email, check_deliverability=False).normalized.lower()
        except EmailNotValidError as exc:
            raise AppError(str(exc), code="invalid_email") from exc
    company = None
    if body.company_name or body.company_domain:
        company, _ = upsert_company(db, ctx.workspace_id, CompanyRecord(
            provider="manual", ref=None, name=body.company_name or body.company_domain, domain=body.company_domain,
            website=f"https://{body.company_domain}" if body.company_domain else None, fields=["name", "domain"]), False)
    parts = body.full_name.split(" ", 1)
    contact, created = upsert_contact(db, ctx.workspace_id, ContactRecord(
        provider="manual", ref=None, full_name=body.full_name, first_name=parts[0], last_name=parts[1] if len(parts) > 1 else None,
        title=body.title, email=email, email_status="unverified" if email else "unavailable", linkedin_url=body.linkedin_url,
        country=body.country), company, False)
    if not created:
        raise AppError("A contact with this email already exists.", code="duplicate")
    db.commit()
    return contact_out(contact, company)


class ContactPatch(BaseModel):
    status: str | None = None
    title: str | None = Field(default=None, max_length=250)
    owner_user_id: uuid.UUID | None = None


@router.patch("/contacts/{contact_id}")
def update_contact(contact_id: uuid.UUID, body: ContactPatch, ctx: WorkspaceContext = Depends(member_ctx),
                   db: Session = Depends(get_db)):
    c = _contact(db, ctx, contact_id)
    data = body.model_dump(exclude_unset=True)
    if "status" in data:
        if data["status"] not in LEAD_STATUSES:
            raise AppError("Invalid status", code="invalid_status")
        if c.status in ("unsubscribed",) and data["status"] != "unsubscribed":
            raise AppError("Unsubscribed contacts cannot be re-activated.", code="suppressed")
    for k, v in data.items():
        setattr(c, k, v)
    db.commit()
    return contact_out(c, c.company)


@router.delete("/contacts/{contact_id}", status_code=204)
def delete_contact(contact_id: uuid.UUID, ctx: WorkspaceContext = Depends(admin_ctx), db: Session = Depends(get_db)):
    """Erase a person's data (keeps their address on the suppression list so they are never contacted again)."""
    erase_contact(db, ctx, contact_id)
    db.commit()
