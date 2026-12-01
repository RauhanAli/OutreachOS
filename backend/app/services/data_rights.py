"""Data export and deletion (GDPR-style access & erasure)."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.inspection import inspect
from sqlalchemy.orm import Session

from app.core.errors import AppError, NotFound
from app.models import (
    ICP,
    BusinessProfile,
    Campaign,
    Company,
    CompanyResearch,
    Contact,
    Conversation,
    EmailEvent,
    EmailMessage,
    Enrollment,
    LeadScore,
    Note,
    Opportunity,
    Reply,
    SequenceStep,
    SuppressionEntry,
    Task,
    Workspace,
)
from app.models.enums import SuppressionReason
from app.services.audit import audit, audit_ctx

EXPORT_MODELS = [BusinessProfile, ICP, Company, Contact, CompanyResearch, LeadScore, Campaign, SequenceStep,
                 Enrollment, EmailMessage, EmailEvent, Conversation, Reply, Opportunity, Note, Task, SuppressionEntry]


def _row(obj) -> dict:
    out = {}
    for col in inspect(obj).mapper.column_attrs:
        v = getattr(obj, col.key)
        out[col.key] = v.isoformat() if isinstance(v, datetime) else (str(v) if isinstance(v, uuid.UUID) else v)
    return out


def export_workspace(db: Session, ctx) -> dict:
    data = {"exported_at": datetime.now(UTC).isoformat(), "workspace": {"id": str(ctx.workspace_id), "name": ctx.workspace.name}}
    for model in EXPORT_MODELS:
        rows = db.scalars(select(model).where(model.workspace_id == ctx.workspace_id)).all()
        data[model.__tablename__] = [_row(r) for r in rows]
    return data


def delete_workspace(db: Session, ctx, confirm_name: str) -> None:
    if confirm_name.strip() != ctx.workspace.name:
        raise AppError("Type the workspace name exactly to confirm deletion.", code="confirmation_mismatch")
    remaining = db.scalar(select(func.count()).select_from(Workspace).where(Workspace.organization_id == ctx.organization_id))
    if remaining <= 1:
        raise AppError("You cannot delete your only workspace. Delete the organization instead.", code="last_workspace")
    # Remove provider identities first. If the provider is unavailable this raises and nothing is deleted, so a
    # verified identity can never be left orphaned in the shared provider account for someone else to claim.
    from app.models import SendingDomain
    from app.services.sending_identity import delete_provider_identity

    for d in db.scalars(select(SendingDomain).where(SendingDomain.workspace_id == ctx.workspace_id)).all():
        delete_provider_identity(d)
        # Org-level entry (no workspace_id): audit rows keyed to the workspace are cascade-deleted with it.
        audit(db, "sending_domain.removed", organization_id=ctx.organization_id, actor_user_id=ctx.user.id,
              entity_type="sending_domain", entity_id=d.id,
              meta={"domain": d.domain, "reason": "workspace_deleted", "workspace_id": str(ctx.workspace_id)})
    audit(db, "workspace.deleted", organization_id=ctx.organization_id, actor_user_id=ctx.user.id,
          entity_type="workspace", entity_id=ctx.workspace_id, meta={"name": ctx.workspace.name})
    db.delete(ctx.workspace)  # ON DELETE CASCADE removes all tenant data


def erase_contact(db: Session, ctx, contact_id: uuid.UUID) -> None:
    """Right to erasure: delete the person's data. The email address is kept on the suppression list
    (minimal data, needed to honour the request never to be contacted again)."""
    contact = db.scalar(select(Contact).where(Contact.id == contact_id, Contact.workspace_id == ctx.workspace_id))
    if not contact:
        raise NotFound("Contact not found")
    if contact.email:
        exists = db.scalar(select(SuppressionEntry).where(SuppressionEntry.workspace_id == ctx.workspace_id,
                                                          SuppressionEntry.email == contact.email))
        if not exists:
            db.add(SuppressionEntry(workspace_id=ctx.workspace_id, email=contact.email,
                                    reason=SuppressionReason.erasure.value, source="erasure_request"))
    db.execute(delete(Reply).where(Reply.contact_id == contact.id, Reply.workspace_id == ctx.workspace_id))
    audit_ctx(db, ctx, "contact.erased", "contact", contact.id)
    db.delete(contact)
