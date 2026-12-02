"""Celery tasks. Each user-facing task wraps its work in `run_job`, which records status/progress/errors on a
Job row that the UI polls. Tasks are idempotent with respect to retries (they operate on persisted state)."""

import json
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from app.core.db import SessionLocal
from app.core.errors import AppError
from app.core.logging import log
from app.core.security import decrypt_secret
from app.models import (
    BusinessProfile,
    Campaign,
    Contact,
    EmailMessage,
    Enrollment,
    Integration,
    Job,
    Reply,
    Workspace,
)
from app.services.jobs import run_job
from app.workers.celery_app import celery_app


@celery_app.task(name="app.workers.tasks.analyze_business")
def analyze_business(job_id: str, profile_id: str) -> None:
    from app.agents.graphs import run_business_graph

    def body(db, job: Job):
        return run_business_graph(db, db.get(BusinessProfile, uuid.UUID(profile_id)))

    run_job(job_id, body)


@celery_app.task(name="app.workers.tasks.generate_icps")
def generate_icps(job_id: str, hints: str, count: int) -> None:
    from app.services.business import generate_icps as gen

    run_job(job_id, lambda db, job: gen(db, job, hints, count))


@celery_app.task(name="app.workers.tasks.discover_leads")
def discover_leads(job_id: str, run_id: str) -> None:
    from app.services.discovery import run_discovery

    run_job(job_id, lambda db, job: run_discovery(db, job, uuid.UUID(run_id)))


@celery_app.task(name="app.workers.tasks.process_prospects")
def process_prospects(job_id: str, contact_ids: list[str], icp_id: str | None, force_research: bool) -> None:
    """Research + qualify each contact. One failure doesn't stop the batch; each contact is its own savepoint."""
    from app.agents.graphs import run_prospect_graph

    def body(db, job: Job):
        job.total = len(contact_ids)
        ok, failed, errors = 0, 0, []
        researched_companies: set = set()
        for cid in contact_ids:
            contact = db.scalar(select(Contact).where(Contact.id == uuid.UUID(cid), Contact.workspace_id == job.workspace_id))
            if contact:
                try:
                    with db.begin_nested():
                        force = force_research and contact.company_id not in researched_companies
                        run_prospect_graph(db, contact.id, uuid.UUID(icp_id) if icp_id else None, force)
                        researched_companies.add(contact.company_id)
                    ok += 1
                except AppError as exc:
                    failed += 1
                    errors.append(f"{contact.full_name}: {exc.message}")
                    if exc.code in ("plan_limit_exceeded", "integration_not_configured", "subscription_inactive",
                                    "trial_expired"):
                        job.progress += 1
                        break
            job.progress += 1
            db.commit()
        return {"processed": ok, "failed": failed, "errors": errors[:20]}

    run_job(job_id, body)


@celery_app.task(name="app.workers.tasks.plan_campaign")
def plan_campaign(job_id: str, campaign_id: str, steps: int) -> None:
    from app.agents.definitions import CAMPAIGN_AGENT, CampaignPlanInput
    from app.agents.llm import run_agent
    from app.models import ICP
    from app.services.business import get_profile, profile_dict
    from app.services.campaigns import set_steps

    def body(db, job: Job):
        campaign = db.get(Campaign, uuid.UUID(campaign_id))
        icp = db.get(ICP, campaign.icp_id) if campaign.icp_id else None
        profile = get_profile(db, campaign.workspace_id)
        icp_d = {k: getattr(icp, k) for k in ("name", "industries", "job_titles", "pain_points", "buying_signals")} if icp else {}
        result = run_agent(db, campaign.workspace_id, CAMPAIGN_AGENT,
                           CampaignPlanInput(profile=profile_dict(profile) if profile else {}, icp=icp_d,
                                             style=campaign.writing_style, steps=steps),
                           subject_type="campaign", subject_id=campaign.id)
        set_steps(db, campaign, [s.model_dump() for s in sorted(result.output.steps, key=lambda s: s.step_number)])
        campaign.daily_limit = min(campaign.daily_limit, result.output.recommended_daily_limit)
        return {"steps": len(result.output.steps), "notes": result.output.notes, "simulated": result.simulated}

    run_job(job_id, body)


@celery_app.task(name="app.workers.tasks.draft_campaign")
def draft_campaign(job_id: str, campaign_id: str) -> None:
    from app.services.campaigns import run_drafting

    run_job(job_id, lambda db, job: run_drafting(db, job, uuid.UUID(campaign_id)))


@celery_app.task(name="app.workers.tasks.dispatch_due_emails")
def dispatch_due_emails() -> dict:
    from app.services.campaigns import dispatch_due

    with SessionLocal() as db:
        stats = dispatch_due(db)
    if stats["considered"]:
        log.info("dispatch", **stats)
    return stats


@celery_app.task(name="app.workers.tasks.process_reply", autoretry_for=(ConnectionError,), retry_backoff=True, max_retries=3)
def process_reply(reply_id: str) -> None:
    from app.services.inbox import process_reply as proc

    with SessionLocal() as db:
        reply = db.get(Reply, uuid.UUID(reply_id))
        if not reply or reply.category:
            return  # already processed (idempotent)
        proc(db, reply)
        db.commit()


@celery_app.task(name="app.workers.tasks.poll_inboxes")
def poll_inboxes() -> dict:
    from app.integrations.inbox.imap import InboxError, current_max_uid, fetch_new
    from app.services.inbox import ingest

    polled, new = 0, 0
    with SessionLocal() as db:
        integrations = db.scalars(select(Integration).where(Integration.provider == "imap", Integration.enabled.is_(True))).all()
        for integ in integrations:
            secrets = json.loads(decrypt_secret(integ.secret_encrypted) or "{}") if integ.secret_encrypted else {}
            cfg = integ.config or {}
            server = (cfg.get("host", ""), int(cfg.get("port", 993)), cfg.get("username", ""), secrets.get("password", ""))
            try:
                if "last_uid" not in (integ.cursor or {}):
                    # No cursor yet: start from the newest message instead of importing the whole mailbox history.
                    integ.cursor = {**(integ.cursor or {}), "last_uid": current_max_uid(*server)}
                    integ.status, integ.last_error, integ.last_checked_at = "ok", None, datetime.now(UTC)
                    db.commit()
                    continue
                emails, max_uid = fetch_new(*server, int(integ.cursor["last_uid"]))
                integ.status, integ.last_error = "ok", None
            except InboxError as exc:
                integ.status, integ.last_error = "error", str(exc)
                integ.last_checked_at = datetime.now(UTC)
                db.commit()
                continue
            polled += 1
            for em in emails:
                reply = ingest(db, em, workspace_id=integ.workspace_id)
                if reply and not reply.category:
                    db.commit()
                    process_reply.delay(str(reply.id))
                    new += 1
            integ.cursor = {**(integ.cursor or {}), "last_uid": max_uid}
            integ.last_checked_at = datetime.now(UTC)
            db.commit()
    return {"polled": polled, "new_replies": new}


@celery_app.task(name="app.workers.tasks.reconcile_stuck")
def reconcile_stuck() -> dict:
    """Recover from worker crashes: fail jobs stuck 'running', and release messages stuck in 'sending'."""
    now = datetime.now(UTC)
    with SessionLocal() as db:
        jobs = db.execute(update(Job).where(Job.status.in_(["running", "queued"]), Job.updated_at < now - timedelta(hours=2))
                          .values(status="failed", error="Timed out (worker interrupted). Please retry.", finished_at=now)).rowcount
        stuck = db.scalars(select(EmailMessage).where(EmailMessage.status == "sending",
                                                      EmailMessage.updated_at < now - timedelta(minutes=30))).all()
        for m in stuck:
            # The transport is recorded before each attempt. Retrying is only safe where the provider deduplicates on
            # our idempotency key (Resend, 24 h) or nothing leaves the server (dev sink); SES has no such key, so a
            # human must check whether the email went out.
            if m.transport in ("resend", "dev_sink") and m.attempts < 5:
                m.status = "approved"
                if m.enrollment_id:
                    db.execute(update(Enrollment).where(Enrollment.id == m.enrollment_id, Enrollment.status == "active")
                               .values(next_send_at=now))
            else:
                m.status, m.error = "failed", "Send outcome unknown after a worker crash — verify before resending."
                if m.enrollment_id:
                    db.execute(update(Enrollment).where(Enrollment.id == m.enrollment_id, Enrollment.status == "active")
                               .values(status="failed", next_send_at=None, error=m.error))
        db.commit()
    return {"jobs_failed": jobs, "messages_released": len(stuck)}


def workspace_exists(db, ws_id) -> bool:
    return db.get(Workspace, ws_id) is not None


@celery_app.task(name="app.workers.tasks.monitor")
def monitor() -> dict:
    """Heartbeat + alert evaluation (services/monitoring.py)."""
    from app.services.monitoring import run_checks

    with SessionLocal() as db:
        return run_checks(db)


@celery_app.task(name="app.workers.tasks.refresh_sending_domains")
def refresh_sending_domains() -> dict:
    """Poll the provider for pending domains (and re-check verified ones every 6 h, so removed DNS records stop sends)."""
    from app.services.sending_identity import refresh_due

    with SessionLocal() as db:
        stats = refresh_due(db)
    if stats["checked"] or stats["errors"]:
        log.info("sending_domains_refreshed", **stats)
    return stats
