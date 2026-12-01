import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, IdMixin, TimestampMixin
from app.models.base import WorkspaceScoped


class Campaign(IdMixin, TimestampMixin, WorkspaceScoped, Base):
    __tablename__ = "campaigns"
    name: Mapped[str] = mapped_column(String(200))
    icp_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("icps.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(20), default="draft")
    writing_style: Mapped[str] = mapped_column(String(40), default="consultative")
    sender_name: Mapped[str] = mapped_column(String(200), default="")
    sender_email: Mapped[str] = mapped_column(String(320), default="")
    reply_to: Mapped[str | None] = mapped_column(String(320))
    daily_limit: Mapped[int] = mapped_column(Integer, default=30)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    send_window_start: Mapped[int] = mapped_column(Integer, default=9)  # local hour, inclusive
    send_window_end: Mapped[int] = mapped_column(Integer, default=17)  # local hour, exclusive
    send_days: Mapped[list[int]] = mapped_column(ARRAY(Integer), default=lambda: [0, 1, 2, 3, 4])  # Mon=0
    stop_on_reply: Mapped[bool] = mapped_column(Boolean, default=True)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    launched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    steps: Mapped[list["SequenceStep"]] = relationship(
        back_populates="campaign", order_by="SequenceStep.step_number", cascade="all, delete-orphan"
    )


class SequenceStep(IdMixin, TimestampMixin, WorkspaceScoped, Base):
    __tablename__ = "sequence_steps"
    __table_args__ = (UniqueConstraint("campaign_id", "step_number"),)
    campaign_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    step_number: Mapped[int] = mapped_column(Integer)  # 1 = initial email
    delay_days: Mapped[int] = mapped_column(Integer, default=0)  # days after the previous step was sent
    angle: Mapped[str] = mapped_column(Text, default="")  # instruction for the personalization agent

    campaign: Mapped[Campaign] = relationship(back_populates="steps")


class Enrollment(IdMixin, TimestampMixin, WorkspaceScoped, Base):
    __tablename__ = "enrollments"
    __table_args__ = (
        UniqueConstraint("campaign_id", "contact_id"),
        Index("ix_enrollments_due", "status", "next_send_at"),
    )
    campaign_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    contact_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="drafting")
    current_step: Mapped[int] = mapped_column(Integer, default=0)  # last sent step number
    next_send_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)


class EmailMessage(IdMixin, TimestampMixin, WorkspaceScoped, Base):
    """Outbound email. Inbound mail lives in `replies`."""

    __tablename__ = "email_messages"
    __table_args__ = (
        Index("ix_email_messages_ws_status", "workspace_id", "status"),
        Index("ix_email_messages_campaign", "campaign_id", "status"),
    )
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("campaigns.id", ondelete="CASCADE"))
    enrollment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("enrollments.id", ondelete="CASCADE"), index=True
    )
    contact_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="CASCADE"), index=True)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="SET NULL"), index=True
    )
    step_number: Mapped[int | None] = mapped_column(Integer)
    to_email: Mapped[str] = mapped_column(String(320))
    from_email: Mapped[str] = mapped_column(String(320), default="")
    subject: Mapped[str] = mapped_column(String(500))
    body_text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    generated_by_ai: Mapped[bool] = mapped_column(Boolean, default=False)
    simulated: Mapped[bool] = mapped_column(Boolean, default=False)
    writing_style: Mapped[str | None] = mapped_column(String(40))
    personalization: Mapped[list] = mapped_column(JSONB, default=list)  # [{claim, signal_id, source_url}]
    quality_flags: Mapped[list] = mapped_column(JSONB, default=list)  # deterministic lint warnings
    agent_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    transport: Mapped[str | None] = mapped_column(String(30))
    provider_message_id: Mapped[str | None] = mapped_column(String(300), index=True)
    message_id_header: Mapped[str | None] = mapped_column(String(300), unique=True)
    idempotency_key: Mapped[str] = mapped_column(String(100), unique=True, default=lambda: uuid.uuid4().hex)
    in_reply_to_reply_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))  # set for responses to replies
    error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)


class EmailEvent(IdMixin, WorkspaceScoped, Base):
    __tablename__ = "email_events"
    __table_args__ = (
        Index("uq_email_events_provider_event", "provider", "provider_event_id", unique=True,
              postgresql_where=text("provider_event_id IS NOT NULL")),
        Index("ix_email_events_ws_type_time", "workspace_id", "type", "occurred_at"),
    )
    message_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("email_messages.id", ondelete="CASCADE"), index=True)
    type: Mapped[str] = mapped_column(String(30))  # sent | delivered | bounced | complained | failed
    provider: Mapped[str] = mapped_column(String(30))
    provider_event_id: Mapped[str | None] = mapped_column(String(200))
    simulated: Mapped[bool] = mapped_column(Boolean, default=False)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SuppressionEntry(IdMixin, TimestampMixin, WorkspaceScoped, Base):
    __tablename__ = "suppression_entries"
    __table_args__ = (UniqueConstraint("workspace_id", "email"),)
    email: Mapped[str] = mapped_column(String(320))
    reason: Mapped[str] = mapped_column(String(20))
    source: Mapped[str] = mapped_column(String(100), default="")
    note: Mapped[str | None] = mapped_column(Text)
