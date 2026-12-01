"""Accounts: registration, sessions (refresh-token rotation), password reset, invitations, workspaces."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, Conflict, Forbidden, LimitExceeded, NotFound
from app.core.security import (
    create_access_token,
    hash_password,
    hash_token,
    needs_rehash,
    new_opaque_token,
    verify_password,
)
from app.integrations.email.transports import send_system_email
from app.models import (
    Invitation,
    Membership,
    Organization,
    PasswordResetToken,
    RefreshToken,
    Subscription,
    User,
    Workspace,
)
from app.models.enums import ROLE_RANK, Role
from app.models.identity import DEFAULT_WORKSPACE_SETTINGS
from app.services.audit import audit
from app.services.usage import plan_limits

# A precomputed hash so login timing doesn't reveal whether an email exists.
_DUMMY_HASH = hash_password("timing-equaliser-not-a-password")


def normalize_email(email: str) -> str:
    return email.strip().lower()


def validate_password_strength(password: str) -> None:
    if len(password) < 10:
        raise AppError("Password must be at least 10 characters.", code="weak_password")
    if password.lower() == password or not any(c.isdigit() for c in password):
        raise AppError("Use a mix of upper/lower-case letters and at least one digit.", code="weak_password")


def register(db: Session, *, email: str, password: str, full_name: str, company_name: str) -> tuple[User, Workspace]:
    email = normalize_email(email)
    validate_password_strength(password)
    if db.scalar(select(User.id).where(User.email == email)):
        raise Conflict("An account with this email already exists.", code="email_taken")
    user = User(email=email, password_hash=hash_password(password), full_name=full_name.strip())
    org = Organization(name=company_name.strip() or f"{full_name}'s company")
    db.add_all([user, org])
    db.flush()
    db.add(Membership(organization_id=org.id, user_id=user.id, role=Role.owner.value))
    ws = Workspace(organization_id=org.id, name=org.name, settings=dict(DEFAULT_WORKSPACE_SETTINGS))
    db.add(ws)
    db.add(Subscription(organization_id=org.id, plan="starter", status="trialing",
                        trial_ends_at=datetime.now(UTC) + timedelta(days=settings.trial_days)))
    db.flush()
    audit(db, "user.registered", organization_id=org.id, workspace_id=ws.id, actor_user_id=user.id)
    return user, ws


def authenticate(db: Session, email: str, password: str) -> User | None:
    user = db.scalar(select(User).where(User.email == normalize_email(email)))
    if not user:
        verify_password(password, _DUMMY_HASH)
        return None
    if not user.is_active or not verify_password(password, user.password_hash):
        return None
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    user.last_login_at = datetime.now(UTC)
    return user


def issue_session(db: Session, user: User, user_agent: str | None = None, family_id: uuid.UUID | None = None) -> tuple[str, str]:
    refresh = new_opaque_token()
    db.add(RefreshToken(
        user_id=user.id, token_hash=hash_token(refresh), family_id=family_id or uuid.uuid4(),
        expires_at=datetime.now(UTC) + timedelta(days=settings.refresh_token_ttl_days),
        user_agent=(user_agent or "")[:300],
    ))
    return create_access_token(user.id), refresh


def rotate_refresh(db: Session, refresh: str, user_agent: str | None = None) -> tuple[User, str, str] | None:
    """Exchange a refresh token for a new pair. Reuse of a revoked token revokes the whole family
    (signals token theft)."""
    row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_token(refresh)).with_for_update())
    now = datetime.now(UTC)
    if not row:
        return None
    if row.revoked_at is not None:
        db.execute(update(RefreshToken).where(RefreshToken.family_id == row.family_id, RefreshToken.revoked_at.is_(None))
                   .values(revoked_at=now))
        audit(db, "auth.refresh_token_reuse", actor_user_id=row.user_id)
        return None
    if row.expires_at < now:
        return None
    user = db.get(User, row.user_id)
    if not user or not user.is_active:
        return None
    row.revoked_at = now
    access, new_refresh = issue_session(db, user, user_agent, family_id=row.family_id)
    return user, access, new_refresh


def revoke_refresh(db: Session, refresh: str | None) -> None:
    if refresh:
        db.execute(update(RefreshToken).where(RefreshToken.token_hash == hash_token(refresh))
                   .values(revoked_at=datetime.now(UTC)))


def request_password_reset(db: Session, email: str) -> str | None:
    """Always behaves the same to the caller. Returns the link (for dev display) if one was sent."""
    user = db.scalar(select(User).where(User.email == normalize_email(email)))
    if not user:
        return None
    token = new_opaque_token()
    db.add(PasswordResetToken(user_id=user.id, token_hash=hash_token(token),
                              expires_at=datetime.now(UTC) + timedelta(hours=1)))
    link = f"{settings.app_base_url}/reset-password?token={token}"
    send_system_email(user.email, f"Reset your {settings.app_name} password",
                      f"Someone requested a password reset for your account.\n\nReset it here (valid for 1 hour):\n{link}\n\n"
                      "If this wasn't you, you can ignore this email.")
    return link


def reset_password(db: Session, token: str, new_password: str) -> None:
    validate_password_strength(new_password)
    row = db.scalar(select(PasswordResetToken).where(PasswordResetToken.token_hash == hash_token(token)).with_for_update())
    now = datetime.now(UTC)
    if not row or row.used_at or row.expires_at < now:
        raise AppError("This reset link is invalid or has expired.", code="invalid_token")
    user = db.get(User, row.user_id)
    user.password_hash = hash_password(new_password)
    row.used_at = now
    # Sign out every session.
    db.execute(update(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None)).values(revoked_at=now))
    audit(db, "auth.password_reset", actor_user_id=user.id)


def change_password(db: Session, user: User, current: str, new: str) -> None:
    if not verify_password(current, user.password_hash):
        raise AppError("Current password is incorrect.", code="invalid_password")
    validate_password_strength(new)
    user.password_hash = hash_password(new)
    audit(db, "auth.password_changed", actor_user_id=user.id)


# --- Workspaces & membership -------------------------------------------------------------------

def list_user_workspaces(db: Session, user: User) -> list[dict]:
    rows = db.execute(
        select(Workspace, Membership.role, Organization.name)
        .join(Membership, Membership.organization_id == Workspace.organization_id)
        .join(Organization, Organization.id == Workspace.organization_id)
        .where(Membership.user_id == user.id)
        .order_by(Workspace.created_at)
    ).all()
    return [{"id": ws.id, "name": ws.name, "organization_id": ws.organization_id, "organization_name": org_name,
             "role": role} for ws, role, org_name in rows]


def create_workspace(db: Session, ctx, name: str) -> Workspace:
    ctx.require(Role.admin)
    _, limits = plan_limits(db, ctx.organization_id)
    count = db.scalar(select(func.count()).select_from(Workspace).where(Workspace.organization_id == ctx.organization_id))
    if count >= limits.get("workspaces", 1):
        raise LimitExceeded("Your plan's workspace limit has been reached.")
    ws = Workspace(organization_id=ctx.organization_id, name=name.strip(), settings=dict(DEFAULT_WORKSPACE_SETTINGS))
    db.add(ws)
    db.flush()
    audit(db, "workspace.created", organization_id=ctx.organization_id, workspace_id=ws.id, actor_user_id=ctx.user.id)
    return ws


def invite_member(db: Session, ctx, email: str, role: Role) -> tuple[Invitation, str]:
    ctx.require(Role.admin)
    if role == Role.owner and ctx.role != Role.owner:
        raise Forbidden("Only owners can invite owners.")
    email = normalize_email(email)
    _, limits = plan_limits(db, ctx.organization_id)
    seats = db.scalar(select(func.count()).select_from(Membership).where(Membership.organization_id == ctx.organization_id))
    pending = db.scalar(select(func.count()).select_from(Invitation).where(
        Invitation.organization_id == ctx.organization_id, Invitation.accepted_at.is_(None),
        Invitation.revoked_at.is_(None), Invitation.expires_at > datetime.now(UTC)))
    if seats + pending >= limits.get("seats", 1):
        raise LimitExceeded("Your plan's seat limit has been reached.")
    existing = db.scalar(select(Membership).join(User).where(
        Membership.organization_id == ctx.organization_id, User.email == email))
    if existing:
        raise Conflict("That person is already a member.")
    token = new_opaque_token()
    inv = Invitation(organization_id=ctx.organization_id, email=email, role=role.value, token_hash=hash_token(token),
                     invited_by=ctx.user.id, expires_at=datetime.now(UTC) + timedelta(days=7))
    db.add(inv)
    db.flush()
    link = f"{settings.app_base_url}/accept-invite?token={token}"
    send_system_email(email, f"You've been invited to {ctx.workspace.organization.name} on {settings.app_name}",
                      f"{ctx.user.full_name or ctx.user.email} invited you to join as {role.value}.\n\nAccept: {link}\n"
                      "This link expires in 7 days.")
    audit(db, "member.invited", organization_id=ctx.organization_id, actor_user_id=ctx.user.id,
          entity_type="invitation", entity_id=inv.id, meta={"email": email, "role": role.value})
    return inv, link


def accept_invitation(db: Session, token: str, user: User) -> Membership:
    inv = db.scalar(select(Invitation).where(Invitation.token_hash == hash_token(token)).with_for_update())
    now = datetime.now(UTC)
    if not inv or inv.accepted_at or inv.revoked_at or inv.expires_at < now:
        raise AppError("This invitation is invalid or has expired.", code="invalid_token")
    if inv.email != user.email:
        raise Forbidden("This invitation was sent to a different email address.")
    if db.scalar(select(Membership).where(Membership.organization_id == inv.organization_id, Membership.user_id == user.id)):
        raise Conflict("You are already a member.")
    m = Membership(organization_id=inv.organization_id, user_id=user.id, role=inv.role)
    db.add(m)
    inv.accepted_at = now
    audit(db, "member.joined", organization_id=inv.organization_id, actor_user_id=user.id)
    return m


def change_member_role(db: Session, ctx, membership_id: uuid.UUID, role: Role) -> Membership:
    ctx.require(Role.admin)
    m = db.scalar(select(Membership).where(Membership.id == membership_id, Membership.organization_id == ctx.organization_id))
    if not m:
        raise NotFound("Member not found")
    if (Role(m.role) == Role.owner or role == Role.owner) and ctx.role != Role.owner:
        raise Forbidden("Only owners can change owner roles.")
    if Role(m.role) == Role.owner and role != Role.owner:
        _ensure_other_owner(db, ctx.organization_id, m.id)
    m.role = role.value
    audit(db, "member.role_changed", organization_id=ctx.organization_id, actor_user_id=ctx.user.id,
          entity_type="membership", entity_id=m.id, meta={"role": role.value})
    return m


def remove_member(db: Session, ctx, membership_id: uuid.UUID) -> None:
    m = db.scalar(select(Membership).where(Membership.id == membership_id, Membership.organization_id == ctx.organization_id))
    if not m:
        raise NotFound("Member not found")
    if m.user_id != ctx.user.id:
        ctx.require(Role.admin)
        if ROLE_RANK[Role(m.role)] > ROLE_RANK[ctx.role]:
            raise Forbidden("You cannot remove a member with a higher role.")
    if Role(m.role) == Role.owner:
        _ensure_other_owner(db, ctx.organization_id, m.id)
    db.delete(m)
    audit(db, "member.removed", organization_id=ctx.organization_id, actor_user_id=ctx.user.id,
          entity_type="membership", entity_id=membership_id)


def _ensure_other_owner(db: Session, org_id: uuid.UUID, excluding: uuid.UUID) -> None:
    others = db.scalar(select(func.count()).select_from(Membership).where(
        Membership.organization_id == org_id, Membership.role == Role.owner.value, Membership.id != excluding))
    if not others:
        raise AppError("An organization must keep at least one owner.", code="last_owner")
