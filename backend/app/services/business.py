"""Business profile analysis and ICP management."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.definitions import ICP_AGENT, BusinessInput, ICPInput, SourcePage
from app.agents.llm import run_agent
from app.core.errors import AppError, NotFound
from app.integrations.fetcher import FetchError, crawl_site, normalize_url
from app.models import ICP, BusinessProfile, Job, Workspace
from app.models.enums import ICPStatus, ProfileStatus

BI_KEYWORDS = ("about", "product", "solution", "service", "platform", "feature", "pricing", "customer",
               "industr", "use-case", "case-stud", "why")


def get_profile(db: Session, workspace_id: uuid.UUID) -> BusinessProfile | None:
    return db.scalar(select(BusinessProfile).where(BusinessProfile.workspace_id == workspace_id))


def start_analysis(db: Session, ctx, website_url: str, description: str, products: str, target_market: str) -> BusinessProfile:
    try:
        url = normalize_url(website_url)
    except FetchError as exc:
        raise AppError(str(exc), code="invalid_url") from exc
    profile = get_profile(db, ctx.workspace_id)
    if not profile:
        profile = BusinessProfile(workspace_id=ctx.workspace_id, website_url=url)
        db.add(profile)
    profile.website_url = url
    profile.user_description, profile.user_products, profile.user_target_market = description, products, target_market
    profile.status = ProfileStatus.analyzing.value
    profile.error = None
    db.flush()
    return profile


def fetch_business_pages(url: str) -> tuple[list[SourcePage], list[dict], list[str]]:
    pages, errors = crawl_site(url, BI_KEYWORDS, max_pages=6)
    src = [SourcePage(url=p.final_url, title=p.title, description=p.description, headings=p.headings, text=p.text)
           for p in pages]
    sources = [{"url": p.final_url, "title": p.title, "fetched_at": p.fetched_at} for p in pages]
    return src, sources, errors


def apply_business_output(db: Session, profile: BusinessProfile, out, sources: list[dict], simulated: bool, run_id) -> None:
    profile.overview = out.overview
    profile.value_proposition = out.value_proposition
    profile.products_services = [p.model_dump() for p in out.products_services]
    profile.target_industries = out.target_industries
    profile.customer_types = out.customer_types
    profile.positioning = out.positioning
    profile.differentiators = out.differentiators
    profile.customer_pain_points = out.customer_pain_points
    profile.sources = sources + ([{"note": n} for n in out.insufficient_information] if out.insufficient_information else [])
    profile.simulated = simulated
    profile.last_agent_run_id = run_id
    profile.status = ProfileStatus.ready.value
    profile.approved_at = None


def build_business_input(profile: BusinessProfile, pages: list[SourcePage]) -> BusinessInput:
    return BusinessInput(website_url=profile.website_url, user_description=profile.user_description,
                         user_products=profile.user_products, user_target_market=profile.user_target_market, pages=pages)


EDITABLE_PROFILE_FIELDS = ("overview", "value_proposition", "products_services", "target_industries", "customer_types",
                           "positioning", "differentiators", "customer_pain_points")


def update_profile(db: Session, ctx, data: dict) -> BusinessProfile:
    profile = get_profile(db, ctx.workspace_id)
    if not profile:
        raise NotFound("No business profile yet")
    for k in EDITABLE_PROFILE_FIELDS:
        if k in data:
            setattr(profile, k, data[k])
    if profile.status == ProfileStatus.approved.value:
        profile.status = ProfileStatus.ready.value  # edits require re-approval
        profile.approved_at = None
    return profile


def approve_profile(db: Session, ctx) -> BusinessProfile:
    profile = get_profile(db, ctx.workspace_id)
    if not profile or profile.status not in (ProfileStatus.ready.value, ProfileStatus.approved.value):
        raise AppError("Analyse your website before approving the profile.", code="profile_not_ready")
    if not profile.overview.strip():
        raise AppError("Add an overview before approving.", code="profile_incomplete")
    profile.status = ProfileStatus.approved.value
    profile.approved_at = datetime.now(UTC)
    profile.approved_by = ctx.user.id
    return profile


def profile_dict(p: BusinessProfile) -> dict:
    return {k: getattr(p, k) for k in EDITABLE_PROFILE_FIELDS} | {"website_url": p.website_url}


def seller_summary(p: BusinessProfile | None, workspace: Workspace) -> dict:
    if not p:
        return {"company_name": workspace.name}
    return {"company_name": workspace.settings.get("company_legal_name") or workspace.name, "website": p.website_url,
            "overview": p.overview, "value_proposition": p.value_proposition,
            "products_services": p.products_services, "differentiators": p.differentiators,
            "customer_pain_points": p.customer_pain_points}


# --- ICPs --------------------------------------------------------------------------------------

def generate_icps(db: Session, job: Job, hints: str, count: int) -> dict:
    profile = get_profile(db, job.workspace_id)
    if not profile or profile.status != ProfileStatus.approved.value:
        raise AppError("Approve your business profile before generating ICPs.", code="profile_not_approved")
    result = run_agent(db, job.workspace_id, ICP_AGENT, ICPInput(profile=profile_dict(profile), hints=hints, count=count),
                       subject_type="business_profile", subject_id=profile.id)
    created = []
    for d in result.output.icps:
        icp = ICP(workspace_id=job.workspace_id, name=d.name, description=d.description, status=ICPStatus.draft.value,
                  industries=d.industries, company_sizes=d.company_sizes, countries=d.countries,
                  revenue_min_usd=d.revenue_min_usd, revenue_max_usd=d.revenue_max_usd, job_titles=d.job_titles,
                  seniorities=d.seniorities, keywords=d.keywords, personas=[p.model_dump() for p in d.personas],
                  pain_points=d.pain_points, buying_signals=d.buying_signals, rationale=d.rationale,
                  confidence=d.confidence, generated_by_ai=True, simulated=result.simulated)
        db.add(icp)
        db.flush()
        created.append(str(icp.id))
    return {"icp_ids": created, "simulated": result.simulated, "agent_run_id": str(result.run.id)}


def get_icp(db: Session, ctx, icp_id: uuid.UUID) -> ICP:
    icp = db.scalar(select(ICP).where(ICP.id == icp_id, ICP.workspace_id == ctx.workspace_id))
    if not icp:
        raise NotFound("ICP not found")
    return icp
