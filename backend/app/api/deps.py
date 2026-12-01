"""Request dependencies: authentication and the workspace (tenant) boundary.

Every tenant-scoped route depends on `get_ws` (or `require_role(...)`). It resolves the workspace named in the
`X-Workspace-Id` header and verifies the caller is a member of the owning organization. Services receive the
resulting `WorkspaceContext` and must scope every query with `ctx.workspace_id`.
"""

import uuid
from dataclasses import dataclass

from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import get_db
from app.core.errors import Forbidden, NotFound, unauthorized
from app.core.security import decode_access_token
from app.models import Membership, User, Workspace
from app.models.enums import ROLE_RANK, Role

ACCESS_COOKIE = "oos_access"
REFRESH_COOKIE = "oos_refresh"


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token = request.cookies.get(ACCESS_COOKIE)
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth[7:]
    if not token:
        raise unauthorized()
    user_id = decode_access_token(token)
    if not user_id:
        raise unauthorized("Session expired")
    user = db.get(User, user_id)
    if not user or not user.is_active:
        raise unauthorized()
    return user


@dataclass(frozen=True)
class WorkspaceContext:
    user: User
    workspace: Workspace
    role: Role

    @property
    def workspace_id(self) -> uuid.UUID:
        return self.workspace.id

    @property
    def organization_id(self) -> uuid.UUID:
        return self.workspace.organization_id

    def has_role(self, minimum: Role) -> bool:
        return ROLE_RANK[self.role] >= ROLE_RANK[minimum]

    def require(self, minimum: Role) -> None:
        if not self.has_role(minimum):
            raise Forbidden(f"This action requires the {minimum.value} role or higher.")


def resolve_workspace(db: Session, user: User, workspace_id: str | uuid.UUID) -> WorkspaceContext:
    try:
        ws_uuid = uuid.UUID(str(workspace_id))
    except ValueError as exc:
        raise NotFound("Workspace not found") from exc
    row = db.execute(
        select(Workspace, Membership.role)
        .join(Membership, Membership.organization_id == Workspace.organization_id)
        .where(Workspace.id == ws_uuid, Membership.user_id == user.id)
    ).first()
    if not row:
        # Same response whether the workspace doesn't exist or belongs to someone else.
        raise NotFound("Workspace not found")
    return WorkspaceContext(user=user, workspace=row[0], role=Role(row[1]))


def get_ws(
    x_workspace_id: str = Header(..., alias="X-Workspace-Id"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkspaceContext:
    return resolve_workspace(db, user, x_workspace_id)


def require_role(minimum: Role):
    def dep(ctx: WorkspaceContext = Depends(get_ws)) -> WorkspaceContext:
        ctx.require(minimum)
        return ctx

    return dep


member_ctx = require_role(Role.member)
admin_ctx = require_role(Role.admin)
owner_ctx = require_role(Role.owner)


def client_ip(request: Request) -> str:
    """Best-effort client IP for rate limiting. Only the entries appended by our own proxies are trusted: the
    leftmost X-Forwarded-For values are client-controlled and must never be used as a key."""
    peer = request.client.host if request.client else "unknown"
    hops = settings.trusted_proxy_count
    if hops <= 0:
        return peer
    chain = [p.strip() for p in (request.headers.get("x-forwarded-for") or "").split(",") if p.strip()]
    return chain[-hops] if len(chain) >= hops else (chain[0] if chain else peer)
