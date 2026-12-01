import uuid

from sqlalchemy.orm import Session

from app.models import AuditLog


def audit(
    db: Session,
    action: str,
    *,
    organization_id: uuid.UUID | None = None,
    workspace_id: uuid.UUID | None = None,
    actor_user_id: uuid.UUID | None = None,
    entity_type: str | None = None,
    entity_id: uuid.UUID | str | None = None,
    meta: dict | None = None,
    ip: str | None = None,
) -> None:
    """Append an audit record to the current transaction (committed with the action it describes)."""
    db.add(
        AuditLog(
            organization_id=organization_id,
            workspace_id=workspace_id,
            actor_user_id=actor_user_id,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id) if entity_id else None,
            meta=meta or {},
            ip=ip,
        )
    )


def audit_ctx(db: Session, ctx, action: str, entity_type: str | None = None, entity_id=None, **meta) -> None:
    audit(
        db, action,
        organization_id=ctx.organization_id, workspace_id=ctx.workspace_id, actor_user_id=ctx.user.id,
        entity_type=entity_type, entity_id=entity_id, meta=meta,
    )
