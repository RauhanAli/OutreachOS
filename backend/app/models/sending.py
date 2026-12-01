import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TimestampMixin
from app.models.base import WorkspaceScoped


class SendingDomain(IdMixin, TimestampMixin, WorkspaceScoped, Base):
    """A sending domain owned by exactly one workspace. A campaign may only send From an address on a domain that is
    registered to ITS workspace and verified with the active email provider.

    `domain` is globally unique: in a shared provider account the provider holds one identity per domain, so two
    workspaces must never be able to claim the same one."""

    __tablename__ = "sending_domains"
    __table_args__ = (UniqueConstraint("domain"),)

    domain: Mapped[str] = mapped_column(String(253))
    provider: Mapped[str] = mapped_column(String(20))  # resend | ses | dev_sink (the transport it was verified for)
    provider_identity_id: Mapped[str | None] = mapped_column(String(200))  # Resend domain id / SES identity name
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | verified | failed | suspended
    provider_status: Mapped[str | None] = mapped_column(String(40))  # raw status reported by the provider
    simulated: Mapped[bool] = mapped_column(Boolean, default=False)  # dev sink: verification simulated
    dns_records: Mapped[list] = mapped_column(JSONB, default=list)  # [{purpose, type, name, value, priority, status}]
    status_reason: Mapped[str | None] = mapped_column(Text)  # why failed / suspended
    last_error: Mapped[str | None] = mapped_column(Text)  # last provider call error (transient; status unchanged)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
