"""Resolve which lead providers a workspace can use. Credentials come from the workspace's own
integration (encrypted) or, failing that, the platform environment."""

import json
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, NotConfigured
from app.core.security import decrypt_secret
from app.integrations.leads.apollo import ApolloProvider
from app.integrations.leads.base import LeadProvider
from app.integrations.leads.demo import DemoProvider
from app.models import Integration

PROVIDERS = {
    "apollo": {"label": "Apollo.io", "kind": "lead_data", "credentials": ["api_key"], "env": "APOLLO_API_KEY",
               "docs": "https://docs.apollo.io/docs/create-api-key"},
}


def integration_secrets(db: Session, workspace_id: uuid.UUID, provider: str) -> dict | None:
    integ = db.scalar(select(Integration).where(Integration.workspace_id == workspace_id, Integration.provider == provider,
                                                Integration.enabled.is_(True)))
    if integ and integ.secret_encrypted:
        raw = decrypt_secret(integ.secret_encrypted)
        return json.loads(raw) if raw else None
    return None


def available_providers(db: Session, workspace_id: uuid.UUID) -> list[dict]:
    out = []
    apollo_ok = bool(integration_secrets(db, workspace_id, "apollo") or settings.apollo_api_key)
    out.append({"key": "apollo", "label": "Apollo.io", "configured": apollo_ok, "is_demo": False})
    if settings.demo_data_allowed:
        out.append({"key": "demo", "label": DemoProvider.label, "configured": True, "is_demo": True})
    return out


def get_provider(db: Session, workspace_id: uuid.UUID, key: str) -> LeadProvider:
    if key == "demo":
        if not settings.demo_data_allowed:
            raise AppError("Demo data is disabled in this environment.", code="demo_disabled")
        return DemoProvider()
    if key == "apollo":
        secrets = integration_secrets(db, workspace_id, "apollo") or {}
        api_key = secrets.get("api_key") or settings.apollo_api_key
        if not api_key:
            raise NotConfigured("Apollo is not connected. Add your Apollo API key under Integrations.")
        return ApolloProvider(api_key, platform_key=not secrets.get("api_key"))
    raise AppError(f"Unknown provider {key}", code="unknown_provider")
