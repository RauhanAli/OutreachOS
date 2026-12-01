import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import WorkspaceContext, admin_ctx, get_ws, member_ctx
from app.core.db import get_db
from app.core.errors import AppError
from app.models import ICP, AgentRun
from app.models.enums import ICPStatus
from app.services import business as svc
from app.services.audit import audit_ctx
from app.services.jobs import create_job, get_job, job_out
from app.workers import tasks

router = APIRouter(tags=["business"])


def _profile_out(p) -> dict | None:
    if not p:
        return None
    return {"id": str(p.id), "website_url": p.website_url, "status": p.status, "user_description": p.user_description,
            "user_products": p.user_products, "user_target_market": p.user_target_market,
            **{k: getattr(p, k) for k in svc.EDITABLE_PROFILE_FIELDS}, "sources": p.sources, "simulated": p.simulated,
            "error": p.error, "approved_at": p.approved_at, "updated_at": p.updated_at}


@router.get("/business-profile")
def get_profile(ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    return _profile_out(svc.get_profile(db, ctx.workspace_id))


class AnalyzeIn(BaseModel):
    website_url: str = Field(min_length=3, max_length=500)
    description: str = Field(default="", max_length=4000)
    products: str = Field(default="", max_length=4000)
    target_market: str = Field(default="", max_length=2000)


@router.post("/business-profile/analyze", status_code=202)
def analyze(body: AnalyzeIn, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    profile = svc.start_analysis(db, ctx, body.website_url, body.description, body.products, body.target_market)
    job = create_job(db, ctx, "analyze_business", "business_profile", profile.id)
    audit_ctx(db, ctx, "business_profile.analyze", "business_profile", profile.id)
    db.commit()
    tasks.analyze_business.delay(str(job.id), str(profile.id))
    return {"job": job_out(job), "profile": _profile_out(profile)}


class ProfileUpdate(BaseModel):
    overview: str | None = Field(default=None, max_length=3000)
    value_proposition: str | None = Field(default=None, max_length=1500)
    products_services: list[dict] | None = None
    target_industries: list[str] | None = None
    customer_types: list[str] | None = None
    positioning: str | None = Field(default=None, max_length=2000)
    differentiators: list[str] | None = None
    customer_pain_points: list[str] | None = None


@router.patch("/business-profile")
def update_profile(body: ProfileUpdate, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    data = body.model_dump(exclude_unset=True)
    if "products_services" in data:
        data["products_services"] = [{"name": str(p.get("name", ""))[:200], "description": str(p.get("description", ""))[:600]}
                                     for p in data["products_services"]][:20]
    p = svc.update_profile(db, ctx, data)
    db.commit()
    return _profile_out(p)


@router.post("/business-profile/approve")
def approve_profile(ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    p = svc.approve_profile(db, ctx)
    audit_ctx(db, ctx, "business_profile.approved", "business_profile", p.id)
    db.commit()
    return _profile_out(p)


# --- ICPs --------------------------------------------------------------------------------------

def icp_out(i: ICP) -> dict:
    return {"id": str(i.id), "name": i.name, "description": i.description, "status": i.status, "industries": i.industries,
            "company_sizes": i.company_sizes, "countries": i.countries, "revenue_min_usd": i.revenue_min_usd,
            "revenue_max_usd": i.revenue_max_usd, "job_titles": i.job_titles, "seniorities": i.seniorities,
            "keywords": i.keywords, "personas": i.personas, "pain_points": i.pain_points, "buying_signals": i.buying_signals,
            "generated_by_ai": i.generated_by_ai, "simulated": i.simulated, "confidence": i.confidence,
            "rationale": i.rationale, "approved_at": i.approved_at, "created_at": i.created_at}


@router.get("/icps")
def list_icps(ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    rows = db.scalars(select(ICP).where(ICP.workspace_id == ctx.workspace_id, ICP.status != ICPStatus.archived.value)
                      .order_by(ICP.created_at)).all()
    return [icp_out(i) for i in rows]


class GenerateIn(BaseModel):
    hints: str = Field(default="", max_length=1500)
    count: int = Field(default=2, ge=1, le=3)


@router.post("/icps/generate", status_code=202)
def generate(body: GenerateIn, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    profile = svc.get_profile(db, ctx.workspace_id)
    if not profile or profile.status != "approved":
        raise AppError("Approve your business profile before generating ICPs.", code="profile_not_approved")
    job = create_job(db, ctx, "generate_icps", "business_profile", profile.id)
    db.commit()
    tasks.generate_icps.delay(str(job.id), body.hints, body.count)
    return {"job": job_out(job)}


class ICPIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    industries: list[str] = Field(default_factory=list, max_length=30)
    company_sizes: list[str] = Field(default_factory=list, max_length=8)
    countries: list[str] = Field(default_factory=list, max_length=50)
    revenue_min_usd: int | None = Field(default=None, ge=0)
    revenue_max_usd: int | None = Field(default=None, ge=0)
    job_titles: list[str] = Field(default_factory=list, max_length=30)
    seniorities: list[str] = Field(default_factory=list, max_length=11)
    keywords: list[str] = Field(default_factory=list, max_length=30)
    personas: list[dict] = Field(default_factory=list, max_length=6)
    pain_points: list[str] = Field(default_factory=list, max_length=20)
    buying_signals: list[str] = Field(default_factory=list, max_length=20)


@router.post("/icps", status_code=201)
def create_icp(body: ICPIn, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    icp = ICP(workspace_id=ctx.workspace_id, status=ICPStatus.draft.value, **body.model_dump())
    db.add(icp)
    db.commit()
    return icp_out(icp)


class ICPPatch(ICPIn):
    name: str | None = Field(default=None, min_length=1, max_length=200)


@router.patch("/icps/{icp_id}")
def update_icp(icp_id: uuid.UUID, body: ICPPatch, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    icp = svc.get_icp(db, ctx, icp_id)
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(icp, k, v)
    db.commit()
    return icp_out(icp)


@router.post("/icps/{icp_id}/approve")
def approve_icp(icp_id: uuid.UUID, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    icp = svc.get_icp(db, ctx, icp_id)
    if not (icp.industries or icp.job_titles or icp.keywords):
        raise AppError("Add at least industries, job titles or keywords before approving.", code="icp_incomplete")
    icp.status, icp.approved_at, icp.approved_by = ICPStatus.approved.value, datetime.now(UTC), ctx.user.id
    audit_ctx(db, ctx, "icp.approved", "icp", icp.id)
    db.commit()
    return icp_out(icp)


@router.delete("/icps/{icp_id}", status_code=204)
def archive_icp(icp_id: uuid.UUID, ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    svc.get_icp(db, ctx, icp_id).status = ICPStatus.archived.value
    db.commit()


# --- Jobs & agent runs -------------------------------------------------------------------------

@router.get("/jobs/{job_id}")
def job_status(job_id: uuid.UUID, ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    return job_out(get_job(db, ctx, job_id))


@router.get("/agent-runs")
def agent_runs(limit: int = Query(50, ge=1, le=500), agent: str | None = None, ctx: WorkspaceContext = Depends(admin_ctx),
               db: Session = Depends(get_db)):
    q = select(AgentRun).where(AgentRun.workspace_id == ctx.workspace_id)
    if agent:
        q = q.where(AgentRun.agent == agent)
    rows = db.scalars(q.order_by(AgentRun.started_at.desc()).limit(min(limit, 200))).all()
    return [{"id": str(r.id), "agent": r.agent, "prompt_version": r.prompt_version, "model": r.model, "status": r.status,
             "simulated": r.simulated, "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
             "cost_usd": r.cost_usd, "latency_ms": r.latency_ms, "attempts": r.attempts, "error": r.error,
             "started_at": r.started_at} for r in rows]
