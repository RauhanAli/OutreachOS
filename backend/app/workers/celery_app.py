from celery import Celery
from celery.signals import task_failure, task_retry, worker_process_init

from app.core.config import settings

celery_app = Celery("outreachos", broker=settings.redis_url, backend=settings.redis_url, include=["app.workers.tasks"])
celery_app.conf.update(
    task_acks_late=True,  # a task lost to a worker crash is redelivered
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_serializer="json",
    accept_content=["json"],
    result_expires=3600,
    timezone="UTC",
    broker_connection_retry_on_startup=True,
    task_default_retry_delay=30,
    beat_schedule={
        "dispatch-due-emails": {"task": "app.workers.tasks.dispatch_due_emails", "schedule": 60.0},
        "poll-inboxes": {"task": "app.workers.tasks.poll_inboxes", "schedule": 120.0},
        "refresh-sending-domains": {"task": "app.workers.tasks.refresh_sending_domains", "schedule": 600.0},
        "reconcile-stuck-jobs": {"task": "app.workers.tasks.reconcile_stuck", "schedule": 600.0},
        "monitor": {"task": "app.workers.tasks.monitor", "schedule": 300.0},
    },
)


@worker_process_init.connect
def _init_observability(**_kwargs) -> None:
    # Per worker process, after fork: Sentry (its Celery integration auto-enables) and OTel SQLAlchemy traces.
    from app.core.observability import setup_observability

    setup_observability(celery=True)


@task_failure.connect
def _on_task_failure(sender=None, task_id=None, exception=None, **_kwargs) -> None:
    # Sentry's Celery integration captures the exception itself; this feeds the failure-rate alert.
    from app.core.logging import log
    from app.services.monitoring import record_task_failure

    name = getattr(sender, "name", str(sender))
    log.error("task_failed", task=name, task_id=task_id, error=type(exception).__name__ if exception else None)
    record_task_failure(name)


@task_retry.connect
def _on_task_retry(sender=None, reason=None, **_kwargs) -> None:
    from app.core.logging import log

    log.warning("task_retry", task=getattr(sender, "name", str(sender)), reason=str(reason)[:200])
