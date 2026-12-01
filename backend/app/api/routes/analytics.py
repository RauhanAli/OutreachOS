from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents.definitions import INSIGHTS_AGENT
from app.agents.llm import run_agent
from app.api.deps import WorkspaceContext, get_ws, member_ctx
from app.core.db import get_db
from app.models import ICP, BusinessProfile, Campaign, Contact, Reply, Task
from app.services import analytics

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/overview")
def overview(days: int = Query(30, ge=1, le=365), ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    return analytics.overview(db, ctx.workspace_id, days)


@router.post("/insights")
def insights(days: int = Query(30, ge=7, le=365), ctx: WorkspaceContext = Depends(member_ctx), db: Session = Depends(get_db)):
    """Sales Intelligence Agent: narrative briefing over measured metrics only."""
    data = analytics.overview(db, ctx.workspace_id, days)
    metrics = {k: v["value"] for k, v in data["metrics"].items()}
    metrics["campaigns"] = [{k: c[k] for k in ("name", "sent", "replies", "positive", "reply_rate", "bounce_rate")}
                            for c in data["campaigns"]]
    result = run_agent(db, ctx.workspace_id, INSIGHTS_AGENT, metrics, subject_type="workspace", subject_id=ctx.workspace_id)
    out = result.output.model_dump()
    valid = set(metrics)
    for ins in out["insights"]:
        ins["metric_keys"] = [k for k in ins["metric_keys"] if k in valid]  # drop references to non-existent metrics
    db.commit()
    return {**out, "simulated": result.simulated, "kind": "ai_assessment"}


@router.get("/setup")
def setup_progress(ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    """Onboarding checklist for the Overview page."""
    ws = ctx.workspace_id
    profile = db.scalar(select(BusinessProfile).where(BusinessProfile.workspace_id == ws))
    icps = db.scalar(select(func.count()).select_from(ICP).where(ICP.workspace_id == ws, ICP.status == "approved")) or 0
    contacts = db.scalar(select(func.count()).select_from(Contact).where(Contact.workspace_id == ws)) or 0
    scored = db.scalar(select(func.count()).select_from(Contact).where(Contact.workspace_id == ws, Contact.latest_score.isnot(None))) or 0
    campaigns = db.scalar(select(func.count()).select_from(Campaign).where(Campaign.workspace_id == ws)) or 0
    launched = db.scalar(select(func.count()).select_from(Campaign).where(Campaign.workspace_id == ws,
                                                                         Campaign.launched_at.isnot(None))) or 0
    review = db.scalar(select(func.count()).select_from(Reply).where(Reply.workspace_id == ws, Reply.requires_review.is_(True),
                                                                    Reply.handled_at.is_(None))) or 0
    due_tasks = db.scalar(select(func.count()).select_from(Task).where(Task.workspace_id == ws, Task.completed_at.is_(None),
                                                                      Task.due_at <= func.now())) or 0
    s = ctx.workspace.settings or {}
    steps = [
        {"key": "profile", "label": "Analyse & approve your business profile", "done": bool(profile and profile.status == "approved"), "href": "/app/research?tab=profile"},
        {"key": "icp", "label": "Approve an Ideal Customer Profile", "done": icps > 0, "href": "/app/find-leads"},
        {"key": "leads", "label": "Discover leads", "done": contacts > 0, "href": "/app/find-leads"},
        {"key": "research", "label": "Research & qualify leads", "done": scored > 0, "href": "/app/contacts"},
        {"key": "sender", "label": "Set sender identity & postal address", "done": bool(s.get("sender_email") and s.get("postal_address")), "href": "/app/settings"},
        {"key": "campaign", "label": "Create a campaign & approve emails", "done": campaigns > 0, "href": "/app/campaigns"},
        {"key": "launch", "label": "Launch your first campaign", "done": launched > 0, "href": "/app/campaigns"},
    ]
    return {"steps": steps, "replies_needing_review": review, "tasks_due": due_tasks}
