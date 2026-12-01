from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import WorkspaceContext, get_ws, owner_ctx
from app.core.config import settings
from app.core.db import get_db
from app.models import Invoice
from app.services import billing, usage
from app.services.audit import audit_ctx
from app.services.plans import METRICS, get_plans

router = APIRouter(prefix="/billing", tags=["billing"])


@router.get("")
def billing_overview(ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    org_id = ctx.organization_id
    sub = usage.get_subscription(db, org_id)
    plan_key, limits = usage.plan_limits(db, org_id)
    used = usage.usage_for_period(db, org_id)
    invoices = db.scalars(select(Invoice).where(Invoice.organization_id == org_id).order_by(Invoice.created_at.desc()).limit(24)).all()
    return {
        "plan": plan_key,
        "subscription": {"status": sub.status if sub else None, "trial_ends_at": sub.trial_ends_at if sub else None,
                         "current_period_end": sub.current_period_end if sub else None,
                         "cancel_at_period_end": sub.cancel_at_period_end if sub else False,
                         "has_payment_method": bool(sub and sub.stripe_subscription_id)},
        "usage": [{"metric": m, "used": used.get(m, 0), "limit": limits.get(m, 0)} for m in METRICS],
        "limits": limits, "period": usage.current_period(),
        "plans": [{k: p[k] for k in ("key", "name", "price_monthly_usd", "description", "limits", "features")}
                  | {"purchasable": bool(p.get("stripe_price_id"))} for p in get_plans().values()],
        "invoices": [{"id": str(i.id), "number": i.number, "status": i.status, "amount_due_cents": i.amount_due_cents,
                      "amount_paid_cents": i.amount_paid_cents, "currency": i.currency, "hosted_invoice_url": i.hosted_invoice_url,
                      "invoice_pdf": i.invoice_pdf, "created_at": i.created_at} for i in invoices],
        "stripe_configured": bool(settings.stripe_secret_key),
        "can_manage": ctx.role.value == "owner",
    }


class CheckoutIn(BaseModel):
    plan: str


@router.post("/checkout")
def checkout(body: CheckoutIn, ctx: WorkspaceContext = Depends(owner_ctx), db: Session = Depends(get_db)):
    url = billing.create_checkout(db, ctx, body.plan)
    audit_ctx(db, ctx, "billing.checkout_started", plan=body.plan)
    db.commit()
    return {"url": url}


@router.post("/portal")
def portal(ctx: WorkspaceContext = Depends(owner_ctx), db: Session = Depends(get_db)):
    url = billing.create_portal(db, ctx)
    db.commit()
    return {"url": url}
