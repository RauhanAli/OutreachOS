"""Usage metering and plan-limit enforcement (per organization, per UTC calendar month)."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import LimitExceeded
from app.models import Subscription, UsageRecord
from app.services.plans import METRICS, get_plans

ACTIVE_STATUSES = {"trialing", "active", "past_due"}


def current_period(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).strftime("%Y-%m")


def get_subscription(db: Session, organization_id: uuid.UUID) -> Subscription | None:
    return db.scalar(select(Subscription).where(Subscription.organization_id == organization_id))


def plan_limits(db: Session, organization_id: uuid.UUID) -> tuple[str, dict]:
    sub = get_subscription(db, organization_id)
    plan_key = sub.plan if sub else "starter"
    return plan_key, get_plans().get(plan_key, get_plans()["starter"])["limits"]


def usage_for_period(db: Session, organization_id: uuid.UUID, period: str | None = None) -> dict[str, int]:
    period = period or current_period()
    rows = db.execute(
        select(UsageRecord.metric, func.coalesce(func.sum(UsageRecord.quantity), 0))
        .where(UsageRecord.organization_id == organization_id, UsageRecord.period == period)
        .group_by(UsageRecord.metric)
    ).all()
    out = {m: 0 for m in METRICS}
    out.update({m: int(q) for m, q in rows})
    return out


def ensure_active(db: Session, organization_id: uuid.UUID) -> None:
    sub = get_subscription(db, organization_id)
    if not sub:
        return
    if sub.status not in ACTIVE_STATUSES:
        raise LimitExceeded("Your subscription is not active. Update billing to continue.", code="subscription_inactive")
    if sub.status == "trialing" and sub.trial_ends_at and sub.trial_ends_at < datetime.now(UTC) and not sub.stripe_subscription_id:
        raise LimitExceeded("Your free trial has ended. Choose a plan to continue.", code="trial_expired")


def remaining(db: Session, organization_id: uuid.UUID, metric: str) -> int:
    _, limits = plan_limits(db, organization_id)
    used = usage_for_period(db, organization_id).get(metric, 0)
    return max(0, int(limits.get(metric, 0)) - used)


def check_quota(db: Session, organization_id: uuid.UUID, metric: str, quantity: int = 1) -> None:
    ensure_active(db, organization_id)
    left = remaining(db, organization_id, metric)
    if quantity > left:
        raise LimitExceeded(
            f"Plan limit reached for {metric.replace('_', ' ')} this month ({left} remaining).",
            details={"metric": metric, "remaining": left, "requested": quantity},
        )


def record_usage(
    db: Session, organization_id: uuid.UUID, metric: str, quantity: int,
    workspace_id: uuid.UUID | None = None, ref: str | None = None,
) -> None:
    if quantity <= 0:
        return
    db.add(UsageRecord(organization_id=organization_id, workspace_id=workspace_id, metric=metric,
                       quantity=quantity, period=current_period(), ref=ref))
