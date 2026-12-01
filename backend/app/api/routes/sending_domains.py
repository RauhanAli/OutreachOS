"""Per-workspace sending domains. Every route resolves the domain through the caller's workspace; another workspace's
domain is indistinguishable from one that doesn't exist (404). Verification state is only ever read from the
provider; no request field can set it."""

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import WorkspaceContext, admin_ctx, get_ws
from app.core.config import settings
from app.core.db import get_db
from app.core.ratelimit import check_rate_limit
from app.services import sending_identity as svc
from app.services.audit import audit_ctx

router = APIRouter(prefix="/sending-domains", tags=["sending-domains"])


@router.get("")
def list_domains(ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    return {"transport": settings.email_transport, "items": [svc.domain_out(d) for d in svc.list_domains(db, ctx)]}


class DomainIn(BaseModel):
    domain: str = Field(min_length=3, max_length=253)


@router.post("", status_code=201)
def register(body: DomainIn, ctx: WorkspaceContext = Depends(admin_ctx), db: Session = Depends(get_db)):
    check_rate_limit(f"sending-domain:create:{ctx.workspace_id}", limit=20, window_seconds=3600)
    d = svc.register_domain(db, ctx, body.domain)
    db.commit()
    return svc.domain_out(d)


@router.get("/{domain_id}")
def get_domain(domain_id: uuid.UUID, ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    return svc.domain_out(svc.get_domain(db, ctx, domain_id))


@router.post("/{domain_id}/refresh")
def refresh(domain_id: uuid.UUID, ctx: WorkspaceContext = Depends(admin_ctx), db: Session = Depends(get_db)):
    d = svc.get_domain(db, ctx, domain_id)
    check_rate_limit(f"sending-domain:refresh:{d.id}", limit=30, window_seconds=3600)
    svc.refresh_domain(db, d, actor_user_id=ctx.user.id, workspace=ctx.workspace)
    audit_ctx(db, ctx, "sending_domain.refreshed", "sending_domain", d.id, domain=d.domain, status=d.status)
    db.commit()
    return svc.domain_out(d)


@router.delete("/{domain_id}", status_code=204)
def remove(domain_id: uuid.UUID, ctx: WorkspaceContext = Depends(admin_ctx), db: Session = Depends(get_db)):
    svc.remove_domain(db, ctx, svc.get_domain(db, ctx, domain_id))
    db.commit()
