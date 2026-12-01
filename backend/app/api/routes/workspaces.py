import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import WorkspaceContext, admin_ctx, get_ws, owner_ctx
from app.core.config import settings
from app.core.db import get_db
from app.models import AuditLog, Invitation, Membership, User
from app.models.enums import Role
from app.services import accounts
from app.services.audit import audit_ctx
from app.services.data_rights import delete_workspace, export_workspace

router = APIRouter(prefix="/workspace", tags=["workspace"])


class WorkspaceSettingsIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    sender_name: str | None = Field(default=None, max_length=200)
    sender_email: EmailStr | None = None
    reply_to: EmailStr | None = None
    company_legal_name: str | None = Field(default=None, max_length=300)
    postal_address: str | None = Field(default=None, max_length=500)
    daily_send_limit: int | None = Field(default=None, ge=1, le=2000)
    timezone: str | None = Field(default=None, max_length=64)
    auto_send_reply_categories: list[str] | None = None
    auto_send_min_confidence: float | None = Field(default=None, ge=0.5, le=1.0)
    qualification_threshold: int | None = Field(default=None, ge=0, le=100)
    scoring_weights: dict[str, int] | None = None

    @field_validator("auto_send_reply_categories")
    @classmethod
    def _cats(cls, v):
        # Unsubscribe is never auto-replied; it is suppressed. Sensitive categories may be allowed by the owner.
        allowed = {"out_of_office", "need_more_info", "follow_up_later", "interested", "meeting_requested"}
        if v is not None and not set(v) <= allowed:
            raise ValueError(f"Allowed categories: {sorted(allowed)}")
        return v

    @field_validator("scoring_weights")
    @classmethod
    def _weights(cls, v):
        from app.services.scoring import DEFAULT_WEIGHTS

        if v is None:
            return v
        unknown = set(v) - set(DEFAULT_WEIGHTS)
        if unknown:
            raise ValueError(f"Unknown scoring criteria: {sorted(unknown)}; allowed: {sorted(DEFAULT_WEIGHTS)}")
        if any(not 0 <= w <= 100 for w in v.values()):
            raise ValueError("Scoring weights must be between 0 and 100")
        if sum({**DEFAULT_WEIGHTS, **v}.values()) == 0:
            raise ValueError("At least one scoring weight must be above 0")
        return v

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v):
        if v is not None:
            from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
            try:
                ZoneInfo(v)
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise ValueError("Unknown timezone") from exc
        return v


def _ws_out(ctx: WorkspaceContext) -> dict:
    ws = ctx.workspace
    return {
        "id": str(ws.id), "name": ws.name, "organization_id": str(ws.organization_id),
        "organization_name": ws.organization.name, "role": ctx.role.value, "settings": ws.settings,
        "first_campaign_approved_at": ws.first_campaign_approved_at,
        "environment": settings.app_env, "email_transport": settings.email_transport,
        "ai_mode": "live" if settings.anthropic_api_key else ("simulated" if settings.simulated_ai_allowed else "unconfigured"),
        "demo_data_allowed": settings.demo_data_allowed,
    }


@router.get("")
def get_workspace(ctx: WorkspaceContext = Depends(get_ws)):
    return _ws_out(ctx)


@router.patch("")
def update_workspace(body: WorkspaceSettingsIn, ctx: WorkspaceContext = Depends(admin_ctx), db: Session = Depends(get_db)):
    data = body.model_dump(exclude_unset=True)
    if data.get("sender_email"):
        from app.services.sending_identity import ensure_sender_registered

        ensure_sender_registered(db, ctx.workspace_id, str(data["sender_email"]))
    if "name" in data:
        ctx.workspace.name = data.pop("name")
    new_settings = dict(ctx.workspace.settings or {})
    new_settings.update({k: (str(v) if k in ("sender_email", "reply_to") and v else v) for k, v in data.items()})
    ctx.workspace.settings = new_settings
    audit_ctx(db, ctx, "workspace.settings_updated", "workspace", ctx.workspace_id, fields=sorted(data))
    db.commit()
    return _ws_out(ctx)


class CreateWorkspaceIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)


@router.post("/create", status_code=201)
def create_workspace(body: CreateWorkspaceIn, ctx: WorkspaceContext = Depends(admin_ctx), db: Session = Depends(get_db)):
    ws = accounts.create_workspace(db, ctx, body.name)
    db.commit()
    return {"id": str(ws.id), "name": ws.name}


@router.get("/members")
def list_members(ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    rows = db.execute(select(Membership, User).join(User, User.id == Membership.user_id)
                      .where(Membership.organization_id == ctx.organization_id).order_by(Membership.created_at)).all()
    invites = db.scalars(select(Invitation).where(
        Invitation.organization_id == ctx.organization_id, Invitation.accepted_at.is_(None),
        Invitation.revoked_at.is_(None), Invitation.expires_at > datetime.now(UTC))).all()
    return {
        "members": [{"id": str(m.id), "user_id": str(u.id), "email": u.email, "full_name": u.full_name, "role": m.role,
                     "joined_at": m.created_at} for m, u in rows],
        "invitations": [{"id": str(i.id), "email": i.email, "role": i.role, "expires_at": i.expires_at} for i in invites],
    }


class InviteIn(BaseModel):
    email: EmailStr
    role: Role = Role.member


@router.post("/members/invite", status_code=201)
def invite(body: InviteIn, ctx: WorkspaceContext = Depends(admin_ctx), db: Session = Depends(get_db)):
    inv, link = accounts.invite_member(db, ctx, body.email, body.role)
    db.commit()
    out = {"id": str(inv.id), "email": inv.email, "role": inv.role}
    if settings.email_transport == "dev_sink":
        out["dev_invite_link"] = link
    return out


@router.delete("/invitations/{invitation_id}", status_code=204)
def revoke_invitation(invitation_id: uuid.UUID, ctx: WorkspaceContext = Depends(admin_ctx), db: Session = Depends(get_db)):
    inv = db.scalar(select(Invitation).where(Invitation.id == invitation_id, Invitation.organization_id == ctx.organization_id))
    if inv:
        inv.revoked_at = datetime.now(UTC)
        audit_ctx(db, ctx, "member.invitation_revoked", "invitation", inv.id)
        db.commit()


class RoleIn(BaseModel):
    role: Role


@router.patch("/members/{membership_id}")
def change_role(membership_id: uuid.UUID, body: RoleIn, ctx: WorkspaceContext = Depends(admin_ctx),
                db: Session = Depends(get_db)):
    m = accounts.change_member_role(db, ctx, membership_id, body.role)
    db.commit()
    return {"id": str(m.id), "role": m.role}


@router.delete("/members/{membership_id}", status_code=204)
def remove_member(membership_id: uuid.UUID, ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    accounts.remove_member(db, ctx, membership_id)
    db.commit()


@router.get("/audit-log")
def audit_log(limit: int = Query(100, ge=1, le=500), ctx: WorkspaceContext = Depends(admin_ctx), db: Session = Depends(get_db)):
    rows = db.execute(select(AuditLog, User.email).outerjoin(User, User.id == AuditLog.actor_user_id)
                      .where(AuditLog.organization_id == ctx.organization_id)
                      .order_by(AuditLog.created_at.desc()).limit(min(limit, 500))).all()
    return [{"id": str(a.id), "action": a.action, "actor": email, "entity_type": a.entity_type, "entity_id": a.entity_id,
             "meta": a.meta, "created_at": a.created_at, "workspace_id": str(a.workspace_id) if a.workspace_id else None}
            for a, email in rows]


@router.get("/export")
def export(ctx: WorkspaceContext = Depends(admin_ctx), db: Session = Depends(get_db)):
    data = export_workspace(db, ctx)
    audit_ctx(db, ctx, "workspace.exported", "workspace", ctx.workspace_id)
    db.commit()
    return data


class DeleteWorkspaceIn(BaseModel):
    confirm_name: str


@router.post("/delete", status_code=204)
def delete(body: DeleteWorkspaceIn, ctx: WorkspaceContext = Depends(owner_ctx), db: Session = Depends(get_db)):
    delete_workspace(db, ctx, body.confirm_name)
    db.commit()
