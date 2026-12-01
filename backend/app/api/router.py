from fastapi import APIRouter

from app.api.routes import (
    analytics,
    auth,
    billing,
    business,
    campaigns,
    inbox,
    integrations,
    leads,
    pipeline,
    public,
    webhooks,
    workspaces,
)

api_router = APIRouter()
for module in (auth, workspaces, business, leads, campaigns, inbox, pipeline, analytics, integrations, billing, webhooks, public):
    api_router.include_router(module.router)
