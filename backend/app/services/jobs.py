import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import SessionLocal
from app.core.errors import AppError, NotFound
from app.core.logging import log
from app.models import Job
from app.models.enums import JobStatus


def create_job(db: Session, ctx, kind: str, subject_type: str | None = None, subject_id=None, total: int = 0) -> Job:
    job = Job(workspace_id=ctx.workspace_id, kind=kind, status=JobStatus.queued.value, subject_type=subject_type,
              subject_id=subject_id, total=total, created_by=ctx.user.id)
    db.add(job)
    db.flush()
    return job


def get_job(db: Session, ctx, job_id: uuid.UUID) -> Job:
    job = db.scalar(select(Job).where(Job.id == job_id, Job.workspace_id == ctx.workspace_id))
    if not job:
        raise NotFound("Job not found")
    return job


def run_job(job_id: str, fn: Callable[[Session, Job], dict | None]) -> None:
    """Execute a job body in its own transaction; record success/failure on the Job row either way."""
    with SessionLocal() as db:
        job = db.get(Job, uuid.UUID(job_id))
        if not job:
            return
        job.status = JobStatus.running.value
        db.commit()
        try:
            result = fn(db, job) or {}
            job.result = {**(job.result or {}), **result}
            job.status = JobStatus.succeeded.value
            job.finished_at = datetime.now(UTC)
            db.commit()
        except Exception as exc:
            db.rollback()
            job = db.get(Job, uuid.UUID(job_id))
            job.status = JobStatus.failed.value
            job.error = exc.message if isinstance(exc, AppError) else "Unexpected error — see logs."
            job.finished_at = datetime.now(UTC)
            db.commit()
            log.exception("job_failed", job_id=job_id, kind=job.kind)
            if not isinstance(exc, AppError):
                raise


def job_out(job: Job) -> dict:
    return {"id": str(job.id), "kind": job.kind, "status": job.status, "progress": job.progress, "total": job.total,
            "result": job.result, "error": job.error, "subject_type": job.subject_type,
            "subject_id": str(job.subject_id) if job.subject_id else None,
            "created_at": job.created_at, "finished_at": job.finished_at}
