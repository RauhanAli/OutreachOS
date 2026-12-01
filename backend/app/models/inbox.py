import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TimestampMixin
from app.models.base import WorkspaceScoped


class Conversation(IdMixin, TimestampMixin, WorkspaceScoped, Base):
    __tablename__ = "conversations"
    __table_args__ = (UniqueConstraint("workspace_id", "contact_id", "campaign_id"),)
    contact_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="CASCADE"), index=True)
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("campaigns.id", ondelete="SET NULL"))
    subject: Mapped[str] = mapped_column(String(500), default="")
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | needs_review | closed
    unread: Mapped[bool] = mapped_column(Boolean, default=False)


class Reply(IdMixin, TimestampMixin, WorkspaceScoped, Base):
    """Inbound email + its classification and suggested response."""

    __tablename__ = "replies"
    __table_args__ = (
        UniqueConstraint("workspace_id", "provider_message_id"),
        Index("ix_replies_ws_category", "workspace_id", "category"),
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="SET NULL"), index=True)
    in_reply_to_message_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("email_messages.id", ondelete="SET NULL")
    )
    from_email: Mapped[str] = mapped_column(String(320))
    subject: Mapped[str] = mapped_column(String(500), default="")
    body_text: Mapped[str] = mapped_column(Text, default="")
    headers: Mapped[dict] = mapped_column(JSONB, default=dict)
    provider_message_id: Mapped[str] = mapped_column(String(300))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String(30))  # imap | webhook | simulated
    simulated: Mapped[bool] = mapped_column(Boolean, default=False)

    category: Mapped[str | None] = mapped_column(String(30))
    confidence: Mapped[float | None] = mapped_column(Float)
    classification_basis: Mapped[str | None] = mapped_column(String(20))  # rule | ai | human
    classification_reasoning: Mapped[str | None] = mapped_column(Text)
    follow_up_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    suggested_response: Mapped[str | None] = mapped_column(Text)
    response_status: Mapped[str] = mapped_column(String(20), default="none")  # none|pending_review|sent|dismissed
    requires_review: Mapped[bool] = mapped_column(Boolean, default=True)
    review_reason: Mapped[str | None] = mapped_column(String(200))
    handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    handled_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    agent_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    extra: Mapped[dict] = mapped_column(JSONB, default=dict)
