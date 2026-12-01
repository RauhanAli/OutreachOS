"""Plan catalogue. Override any field with PLANS_JSON, e.g.
PLANS_JSON='{"growth": {"limits": {"emails_sent": 20000}}}'."""

import json
from copy import deepcopy

from app.core.config import settings

METRICS = ("leads_discovered", "research_runs", "emails_sent")

_DEFAULT_PLANS: dict[str, dict] = {
    "starter": {
        "name": "Starter",
        "price_monthly_usd": 49,
        "description": "For founders validating outbound.",
        "limits": {"leads_discovered": 250, "research_runs": 250, "emails_sent": 1000, "seats": 2, "workspaces": 1},
        "features": ["AI business analysis & ICPs", "Evidence-backed research", "Approval-first sequences", "Reply AI"],
    },
    "growth": {
        "name": "Growth",
        "price_monthly_usd": 199,
        "description": "For teams running outbound every week.",
        "limits": {"leads_discovered": 2500, "research_runs": 2500, "emails_sent": 10000, "seats": 5, "workspaces": 3},
        "features": ["Everything in Starter", "Multiple ICPs & campaigns", "Custom scoring weights", "Priority support"],
    },
    "agency": {
        "name": "Agency",
        "price_monthly_usd": 599,
        "description": "For agencies running outbound for clients.",
        "limits": {"leads_discovered": 10000, "research_runs": 10000, "emails_sent": 50000, "seats": 20, "workspaces": 25},
        "features": ["Everything in Growth", "Isolated client workspaces", "Audit log export", "Dedicated onboarding"],
    },
}


def _merge(base: dict, override: dict) -> dict:
    out = deepcopy(base)
    for k, v in override.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def get_plans() -> dict[str, dict]:
    plans = deepcopy(_DEFAULT_PLANS)
    if settings.plans_json:
        plans = _merge(plans, json.loads(settings.plans_json))
    prices = {
        "starter": settings.stripe_price_starter,
        "growth": settings.stripe_price_growth,
        "agency": settings.stripe_price_agency,
    }
    for key, plan in plans.items():
        plan["key"] = key
        plan["stripe_price_id"] = prices.get(key)
    return plans


def plan_for_price(price_id: str | None) -> str | None:
    for key, plan in get_plans().items():
        if price_id and plan.get("stripe_price_id") == price_id:
            return key
    return None
