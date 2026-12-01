"""Dispatcher reliability: a failure or crash part-way through a batch must never cause an email to be sent twice."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.integrations.email.transports import SendResult, Transport
from app.models import Campaign, Contact, EmailMessage, Enrollment, SequenceStep, Workspace
from app.services import campaigns as svc
from app.workers.tasks import reconcile_stuck
from tests.conftest import add_verified_domain


class RecordingTransport(Transport):
    """A 'real' transport that records every send and can be told to blow up on specific recipients."""

    def __init__(self, name: str = "ses", explode_on: set[str] | None = None):
        self.name = name
        self.sent: list[str] = []
        self.explode_on = explode_on or set()

    def send(self, email):
        if email.to in self.explode_on:
            raise RuntimeError("unexpected provider response")  # not a TransportError: an unforeseen bug
        self.sent.append(email.to)
        return SendResult(provider_message_id=f"pm-{uuid.uuid4().hex}", transport=self.name)


def _launched_campaign(db, workspace_id: uuid.UUID, n: int) -> list[str]:
    ws = db.get(Workspace, workspace_id)
    ws.settings = {**ws.settings, "sender_email": "alice@acmeco.io", "sender_name": "Alice",
                   "postal_address": "1 Dock Rd", "daily_send_limit": 1000}
    camp = Campaign(workspace_id=ws.id, name="c", status="active", sender_email="alice@acmeco.io", sender_name="Alice",
                    daily_limit=500, send_window_start=0, send_window_end=24, send_days=list(range(7)))
    db.add(camp)
    db.flush()
    db.add(SequenceStep(workspace_id=ws.id, campaign_id=camp.id, step_number=1, delay_days=0))
    emails = []
    for i in range(n):
        email = f"p{i}@prospect-{i}.com"
        c = Contact(workspace_id=ws.id, full_name=f"P {i}", email=email, email_status="verified", status="qualified")
        db.add(c)
        db.flush()
        enr = Enrollment(workspace_id=ws.id, campaign_id=camp.id, contact_id=c.id, status="active",
                         next_send_at=datetime.now(UTC) - timedelta(minutes=1))
        db.add(enr)
        db.flush()
        db.add(EmailMessage(workspace_id=ws.id, campaign_id=camp.id, enrollment_id=enr.id, contact_id=c.id, step_number=1,
                            to_email=email, subject="Hi", body_text="Hello there", status="approved"))
        emails.append(email)
    db.commit()
    add_verified_domain(db, ws.id, "acmeco.io", provider="ses")
    return emails


@pytest.fixture
def ws_id(user_a):
    return uuid.UUID(user_a["workspaces"][0]["id"])


def test_unexpected_error_does_not_roll_back_or_repeat_other_sends(db, ws_id, monkeypatch):
    emails = _launched_campaign(db, ws_id, 3)
    transport = RecordingTransport(explode_on={emails[1]})
    monkeypatch.setattr(svc, "get_transport", lambda: transport)

    stats = svc.dispatch_due(db)
    assert stats["sent"] == 2 and stats["failed"] == 1
    assert sorted(transport.sent) == sorted([emails[0], emails[2]])
    db.expire_all()
    statuses = {m.to_email: m.status for m in db.query(EmailMessage).all()}
    assert statuses[emails[0]] == "sent" and statuses[emails[2]] == "sent"
    # The failing message is left 'sending': the attempt's outcome is unknown, so it is never retried blindly.
    assert statuses[emails[1]] == "sending"

    # Next minute: nothing is sent again — not the successes, not the unknown one.
    svc.dispatch_due(db, now=datetime.now(UTC) + timedelta(minutes=1))
    svc.dispatch_due(db, now=datetime.now(UTC) + timedelta(hours=1))
    assert sorted(transport.sent) == sorted([emails[0], emails[2]])


def test_crash_after_provider_accepts_is_not_resent_on_ses(db, ws_id, monkeypatch):
    emails = _launched_campaign(db, ws_id, 1)
    transport = RecordingTransport(name="ses")
    monkeypatch.setattr(svc, "get_transport", lambda: transport)

    # Simulate the worker dying right after the provider accepted the email, before the outcome is committed.
    real_conv = svc.upsert_conversation

    def crash(*a, **kw):
        raise SystemExit("worker killed")

    monkeypatch.setattr(svc, "upsert_conversation", crash)
    with pytest.raises(SystemExit):
        svc.dispatch_due(db)
    db.rollback()
    monkeypatch.setattr(svc, "upsert_conversation", real_conv)
    assert transport.sent == emails

    svc.dispatch_due(db, now=datetime.now(UTC) + timedelta(hours=1))
    assert transport.sent == emails  # not sent twice

    # The reconciler fails it for a human to check (SES has no idempotency key) and stops the enrollment.
    db.query(EmailMessage).update({EmailMessage.updated_at: datetime.now(UTC) - timedelta(hours=1)})
    db.commit()
    reconcile_stuck()
    db.expire_all()
    msg = db.query(EmailMessage).one()
    assert msg.status == "failed" and "unknown" in msg.error
    assert db.query(Enrollment).one().status == "failed"


def test_reconciler_retries_idempotent_transport(db, ws_id, monkeypatch):
    _launched_campaign(db, ws_id, 1)
    msg = db.query(EmailMessage).one()
    msg.status, msg.transport, msg.attempts = "sending", "resend", 1
    msg.updated_at = datetime.now(UTC) - timedelta(hours=1)
    db.commit()
    reconcile_stuck()
    db.expire_all()
    assert db.query(EmailMessage).one().status == "approved"
