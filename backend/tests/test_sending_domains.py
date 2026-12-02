"""Per-workspace sending identities (B3): registration, provider integration, verification, tenant isolation and
enforcement immediately before sending."""

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx

from app.core.config import settings
from app.integrations.email.domains import DomainProviderError, SESDomains
from app.models import (
    AuditLog,
    Campaign,
    Contact,
    EmailMessage,
    Enrollment,
    SendingDomain,
    SequenceStep,
    Workspace,
)
from app.services import campaigns as campaign_svc
from app.services import sending_identity as svc
from tests.conftest import add_verified_domain
from tests.test_dispatch_reliability import RecordingTransport

RESEND = "https://api.resend.com"


def _ws_id(data) -> uuid.UUID:
    return uuid.UUID(data["workspaces"][0]["id"])


def _resend_domain(status="not_started", rec_status="not_started", did="dom_1", name="acme.io"):
    return {"object": "domain", "id": did, "name": name, "status": status, "region": "us-east-1", "records": [
        {"record": "SPF", "name": "send", "type": "MX", "ttl": "Auto", "status": rec_status,
         "value": "feedback-smtp.us-east-1.amazonses.com", "priority": 10},
        {"record": "SPF", "name": "send", "type": "TXT", "ttl": "Auto", "status": rec_status,
         "value": "\"v=spf1 include:amazonses.com ~all\""},
        {"record": "DKIM", "name": "resend._domainkey", "type": "TXT", "ttl": "Auto", "status": rec_status,
         "value": "p=MIGfMA0GCSqGSIb3DQEB"}]}


@pytest.fixture
def resend(monkeypatch):
    monkeypatch.setattr(settings, "email_transport", "resend")
    monkeypatch.setattr(settings, "resend_api_key", "re_test")
    monkeypatch.setattr(svc, "_dmarc_record", lambda domain, lookup=True: {"purpose": "DMARC", "type": "TXT",
                                                                         "name": f"_dmarc.{domain}", "status": None})
    with respx.mock(assert_all_called=False) as mock:
        yield mock


def _campaign_ready_to_send(db, ws_id: uuid.UUID, sender: str) -> str:
    ws = db.get(Workspace, ws_id)
    ws.settings = {**ws.settings, "sender_email": sender, "sender_name": "S", "postal_address": "1 Dock Rd",
                   "daily_send_limit": 100}
    camp = Campaign(workspace_id=ws_id, name="c", status="active", sender_email=sender, sender_name="S",
                    daily_limit=100, send_window_start=0, send_window_end=24, send_days=list(range(7)))
    db.add(camp)
    db.flush()
    db.add(SequenceStep(workspace_id=ws_id, campaign_id=camp.id, step_number=1, delay_days=0))
    c = Contact(workspace_id=ws_id, full_name="P", email=f"p-{uuid.uuid4().hex[:6]}@prospect.com",
                email_status="verified", status="qualified")
    db.add(c)
    db.flush()
    enr = Enrollment(workspace_id=ws_id, campaign_id=camp.id, contact_id=c.id, status="active",
                     next_send_at=datetime.now(UTC) - timedelta(minutes=1))
    db.add(enr)
    db.flush()
    db.add(EmailMessage(workspace_id=ws_id, campaign_id=camp.id, enrollment_id=enr.id, contact_id=c.id, step_number=1,
                        to_email=c.email, subject="Hi", body_text="Hello", status="approved"))
    db.commit()
    return c.email


# ---------------- registration & provider integration ----------------

def test_dev_sink_registration_is_simulated_and_audited(client, user_a, db):
    r = client.post("/api/v1/sending-domains", json={"domain": "Mail.AcmeCo.io"})
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["domain"] == "mail.acmeco.io" and d["status"] == "verified" and d["simulated"] and d["usable"]
    assert "provider_identity_id" not in d  # provider identifiers are not exposed
    assert client.post("/api/v1/sending-domains", json={"domain": "mail.acmeco.io"}).status_code == 409
    actions = [a["action"] for a in client.get("/api/v1/workspace/audit-log").json()]
    assert "sending_domain.registered" in actions and "sending_domain.status_changed" in actions


@pytest.mark.parametrize("bad", ["gmail.com", "localhost", "not a domain", "1.2.3.4", "-bad-.com", "a" * 64 + ".com"])
def test_invalid_or_unownable_domains_rejected(client, user_a, bad):
    assert client.post("/api/v1/sending-domains", json={"domain": bad}).status_code == 400


def test_resend_register_refresh_verify_and_status_from_provider_only(client, user_a, db, resend):
    resend.post(f"{RESEND}/domains").mock(return_value=httpx.Response(200, json=_resend_domain()))
    # A client claiming "verified" is ignored: only the provider's answer counts.
    r = client.post("/api/v1/sending-domains", json={"domain": "acme.io", "status": "verified"})
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["status"] == "pending" and not d["usable"] and d["provider"] == "resend" and not d["simulated"]
    purposes = {(x["purpose"], x["type"]) for x in d["dns_records"]}
    assert {("SPF", "MX"), ("SPF", "TXT"), ("DKIM", "TXT"), ("DMARC", "TXT")} <= purposes
    assert resend.calls[0].request.headers["authorization"] == "Bearer re_test"

    # Provider still pending → unchanged.
    verify = resend.post(f"{RESEND}/domains/dom_1/verify").mock(return_value=httpx.Response(200, json={"object": "domain", "id": "dom_1"}))
    get = resend.get(f"{RESEND}/domains/dom_1").mock(return_value=httpx.Response(200, json=_resend_domain("pending", "pending")))
    assert client.post(f"/api/v1/sending-domains/{d['id']}/refresh").json()["status"] == "pending"
    assert verify.called

    # Provider verifies → verified, timestamped, status change audited with the actor.
    get.mock(return_value=httpx.Response(200, json=_resend_domain("verified", "verified")))
    out = client.post(f"/api/v1/sending-domains/{d['id']}/refresh").json()
    assert out["status"] == "verified" and out["verified_at"] and out["usable"]
    change = db.query(AuditLog).filter_by(action="sending_domain.status_changed").order_by(AuditLog.created_at.desc()).first()
    assert change.meta["to"] == "verified" and change.actor_user_id and change.organization_id


def test_provider_outage_never_changes_status(client, user_a, db, resend):
    resend.post(f"{RESEND}/domains").mock(return_value=httpx.Response(200, json=_resend_domain("verified", "verified")))
    d = client.post("/api/v1/sending-domains", json={"domain": "acme.io"}).json()
    assert d["status"] == "verified"
    resend.post(f"{RESEND}/domains/dom_1/verify").mock(return_value=httpx.Response(503))
    out = client.post(f"/api/v1/sending-domains/{d['id']}/refresh").json()
    assert out["status"] == "verified" and "will retry" in out["last_error"]
    resend.post(f"{RESEND}/domains/dom_1/verify").mock(side_effect=httpx.ConnectTimeout("t"))
    assert client.post(f"/api/v1/sending-domains/{d['id']}/refresh").json()["status"] == "verified"


def test_registration_provider_failure_leaves_no_claim(client, user_a, db, resend):
    resend.post(f"{RESEND}/domains").mock(return_value=httpx.Response(503))
    r = client.post("/api/v1/sending-domains", json={"domain": "acme.io"})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "provider_unavailable"
    assert db.query(SendingDomain).count() == 0
    resend.post(f"{RESEND}/domains").mock(return_value=httpx.Response(401, json={"name": "missing_api_key", "message": "nope"}))
    r = client.post("/api/v1/sending-domains", json={"domain": "acme.io"})
    # Platform credential problem: the customer gets a neutral message, operators get the details in logs/alerts.
    assert r.json()["detail"]["code"] == "provider_misconfigured" and "key" not in r.json()["detail"]["message"].lower()
    assert db.query(SendingDomain).count() == 0


@pytest.mark.parametrize("status,body,kind", [
    (403, {"name": "validation_error", "message": "The domain acme.io is already registered to another account."}, "duplicate"),
    (403, {"name": "restricted_api_key", "message": "This API key is restricted to only send emails"}, "auth"),
    (401, {"name": "restricted_api_key", "message": "restricted"}, "auth"),
    (403, {"name": "suspended_api_key", "message": "suspended"}, "auth"),
    (400, {"name": "validation_error", "message": "API key is invalid"}, "auth"),
    (403, {"name": "invalid_permission", "message": "scopes"}, "auth"),
    (503, {"name": "dns_lookup_failed", "message": "retry"}, "transient"),
    (429, {"name": "rate_limit_exceeded", "message": "slow down"}, "transient"),
    (422, {"name": "missing_required_field", "message": "name"}, "rejected"),
])
def test_resend_errors_classified_by_name_not_status(status, body, kind):
    from app.integrations.email.domains import ResendDomains

    err = ResendDomains.classify(status, httpx.Response(status, json=body))
    assert err.kind == kind, (status, body)


def test_resend_duplicate_domain_is_409_not_a_key_error(client, user_a, db, resend):
    resend.post(f"{RESEND}/domains").mock(return_value=httpx.Response(403, json={
        "name": "validation_error", "message": "The domain acme.io is already registered to another account."}))
    r = client.post("/api/v1/sending-domains", json={"domain": "acme.io"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "domain_unavailable"
    assert "already registered" in r.json()["detail"]["message"]
    assert db.query(SendingDomain).count() == 0


def test_resend_tracking_record_is_optional():
    from app.integrations.email.domains import ResendDomains

    data = _resend_domain()
    data["records"].append({"record": "Tracking", "name": "links", "type": "CNAME", "value": "links1.resend-dns.com",
                            "status": "not_started"})
    recs = ResendDomains._state(data).records
    assert [r["required"] for r in recs if r["purpose"] == "Tracking"] == [False]
    assert all(r["required"] for r in recs if r["purpose"] != "Tracking")


def test_dns_removed_after_verification_blocks_sending(client, user_a, db, resend, monkeypatch):
    resend.post(f"{RESEND}/domains").mock(return_value=httpx.Response(200, json=_resend_domain("verified", "verified")))
    d = client.post("/api/v1/sending-domains", json={"domain": "acme.io"}).json()
    resend.get(f"{RESEND}/domains/dom_1").mock(return_value=httpx.Response(200, json=_resend_domain("failed", "failed")))
    # The background refresh (not a user action) detects it.
    row = db.get(SendingDomain, uuid.UUID(d["id"]))
    row.last_checked_at = datetime.now(UTC) - timedelta(hours=7)
    db.commit()
    assert svc.refresh_due(db)["checked"] == 1
    db.expire_all()
    row = db.get(SendingDomain, uuid.UUID(d["id"]))
    assert row.status == "failed" and "no longer reports" in row.status_reason

    transport = RecordingTransport(name="resend")
    monkeypatch.setattr(campaign_svc, "get_transport", lambda: transport)
    _campaign_ready_to_send(db, _ws_id(user_a), "alice@acme.io")
    assert campaign_svc.dispatch_due(db)["deferred"] == 1 and transport.sent == []


def test_remove_deletes_provider_identity_and_keeps_claim_on_failure(client, user_a, db, resend):
    resend.post(f"{RESEND}/domains").mock(return_value=httpx.Response(200, json=_resend_domain()))
    d = client.post("/api/v1/sending-domains", json={"domain": "acme.io"}).json()
    delete = resend.delete(f"{RESEND}/domains/dom_1").mock(return_value=httpx.Response(503))
    r = client.delete(f"/api/v1/sending-domains/{d['id']}")
    assert r.status_code == 400 and r.json()["detail"]["code"] == "provider_unavailable"
    assert db.query(SendingDomain).count() == 1  # claim kept: no orphaned identity for someone else to pick up
    delete.mock(return_value=httpx.Response(200, json={"object": "domain", "id": "dom_1", "deleted": True}))
    assert client.delete(f"/api/v1/sending-domains/{d['id']}").status_code == 204
    assert db.query(SendingDomain).count() == 0
    assert db.query(AuditLog).filter_by(action="sending_domain.removed").count() == 1


def test_background_refresh_verifies_pending_and_times_out_stale(client, user_a, db, resend):
    resend.post(f"{RESEND}/domains").mock(side_effect=[
        httpx.Response(200, json=_resend_domain(did="dom_1", name="a.io")),
        httpx.Response(200, json=_resend_domain(did="dom_2", name="b.io"))])
    a = client.post("/api/v1/sending-domains", json={"domain": "a.io"}).json()
    b = client.post("/api/v1/sending-domains", json={"domain": "b.io"}).json()
    resend.get(f"{RESEND}/domains/dom_1").mock(return_value=httpx.Response(200, json=_resend_domain("verified", did="dom_1")))
    old = db.get(SendingDomain, uuid.UUID(b["id"]))
    old.created_at = datetime.now(UTC) - timedelta(hours=80)
    db.commit()
    svc.refresh_due(db)
    db.expire_all()
    assert db.get(SendingDomain, uuid.UUID(a["id"])).status == "verified"
    assert db.get(SendingDomain, uuid.UUID(b["id"])).status == "failed"


# ---------------- SES adapter (botocore Stubber: real request/response validation) ----------------

def _ses(region="us-east-1"):
    import boto3
    from botocore.stub import Stubber

    client = boto3.client("sesv2", region_name=region, aws_access_key_id="x", aws_secret_access_key="y")  # noqa: S106 - stub only
    return SESDomains(region, client=client), Stubber(client)


def test_ses_create_maps_dkim_and_mail_from_records():
    ses, stub = _ses()
    stub.add_response("create_email_identity", {"IdentityType": "DOMAIN", "VerifiedForSendingStatus": False,
                      "DkimAttributes": {"SigningEnabled": True, "Status": "PENDING", "Tokens": ["t1", "t2", "t3"]}},
                      {"EmailIdentity": "acme.io"})
    stub.add_response("put_email_identity_mail_from_attributes", {},
                      {"EmailIdentity": "acme.io", "MailFromDomain": "bounce.acme.io", "BehaviorOnMxFailure": "USE_DEFAULT_VALUE"})
    with stub:
        state = ses.create("acme.io")
    assert not state.verified and state.provider_status == "pending" and state.identity_id == "acme.io"
    dkim = [r for r in state.records if r["purpose"] == "DKIM"]
    assert [(r["type"], r["name"], r["value"]) for r in dkim][0] == ("CNAME", "t1._domainkey.acme.io", "t1.dkim.amazonses.com")
    assert any(r["type"] == "MX" and r["name"] == "bounce.acme.io" for r in state.records)


def test_ses_verified_requires_success_and_sending_flag():
    ses, stub = _ses()
    stub.add_response("get_email_identity", {"IdentityType": "DOMAIN", "VerificationStatus": "SUCCESS",
                      "VerifiedForSendingStatus": True, "DkimAttributes": {"Status": "SUCCESS", "Tokens": ["t1"]}},
                      {"EmailIdentity": "acme.io"})
    stub.add_response("get_email_identity", {"IdentityType": "DOMAIN", "VerificationStatus": "SUCCESS",
                      "VerifiedForSendingStatus": False, "DkimAttributes": {"Status": "SUCCESS", "Tokens": ["t1"]}},
                      {"EmailIdentity": "acme.io"})
    with stub:
        assert ses.get("acme.io", "acme.io").verified
        assert not ses.get("acme.io", "acme.io").verified


def test_ses_never_adopts_an_existing_identity():
    ses, stub = _ses()
    stub.add_client_error("create_email_identity", service_error_code="AlreadyExistsException", http_status_code=400)
    with stub, pytest.raises(DomainProviderError) as exc:
        ses.create("acme.io")
    assert not exc.value.transient and "already exists" in exc.value.message


def test_ses_throttling_is_transient_and_missing_identity_reported():
    ses, stub = _ses()
    stub.add_client_error("get_email_identity", service_error_code="TooManyRequestsException", http_status_code=429)
    stub.add_client_error("get_email_identity", service_error_code="NotFoundException", http_status_code=404)
    with stub:
        with pytest.raises(DomainProviderError) as e1:
            ses.get("acme.io", "acme.io")
        with pytest.raises(DomainProviderError) as e2:
            ses.get("acme.io", "acme.io")
    assert e1.value.transient and e2.value.not_found


# ---------------- tenant isolation ----------------

def test_other_workspace_cannot_see_use_or_claim_a_domain(client, user_a, make_client, db, monkeypatch):
    d = client.post("/api/v1/sending-domains", json={"domain": "acmeco.io"}).json()
    client_b, data_b = make_client("bob@rival.io", "Rival")
    ws_b = _ws_id(data_b)

    assert client_b.get("/api/v1/sending-domains").json()["items"] == []
    for method, path in [("get", f"/api/v1/sending-domains/{d['id']}"), ("post", f"/api/v1/sending-domains/{d['id']}/refresh"),
                         ("delete", f"/api/v1/sending-domains/{d['id']}")]:
        assert getattr(client_b, method)(path).status_code == 404, path
    r = client_b.post("/api/v1/sending-domains", json={"domain": "acmeco.io"})
    assert r.status_code == 409 and "acme" not in r.json()["detail"]["message"].lower()  # no leak of who owns it
    # Can't configure A's domain as a sender, on the workspace or on a campaign.
    assert client_b.patch("/api/v1/workspace", json={"sender_email": "ceo@acmeco.io"}).status_code == 403
    r = client_b.post("/api/v1/campaigns", json={"name": "x", "sender_email": "ceo@acmeco.io"})
    assert r.status_code == 403

    # Even with the setting forced directly into B's data, the send-time check refuses and nothing is sent.
    transport = RecordingTransport(name="dev_sink")
    monkeypatch.setattr(campaign_svc, "get_transport", lambda: transport)
    _campaign_ready_to_send(db, ws_b, "ceo@acmeco.io")
    stats = campaign_svc.dispatch_due(db)
    assert stats["deferred"] == 1 and stats["sent"] == 0 and transport.sent == []
    enr = db.query(Enrollment).filter_by(workspace_id=ws_b).one()
    assert "not a sending domain of this workspace" in enr.error
    with pytest.raises(svc.SenderNotAuthorized):
        svc.authorize_sender(db, ws_b, "ceo@acmeco.io", "dev_sink")
    assert svc.authorize_sender(db, _ws_id(user_a), "ceo@acmeco.io", "dev_sink").domain == "acmeco.io"


def test_exact_domain_match_only(db, user_a):
    ws = _ws_id(user_a)
    add_verified_domain(db, ws, "acme.io")
    for sender in ("x@mail.acme.io", "x@acme.io.evil.com", "x@evilacme.io", "not-an-email", ""):
        with pytest.raises(svc.SenderNotAuthorized):
            svc.authorize_sender(db, ws, sender, "dev_sink")


def test_stale_unverified_claim_can_be_taken_over_but_fresh_or_verified_cannot(client, user_a, make_client, db, resend):
    resend.post(f"{RESEND}/domains").mock(side_effect=[
        httpx.Response(200, json=_resend_domain(did="dom_a")), httpx.Response(200, json=_resend_domain(did="dom_b"))])
    d = client.post("/api/v1/sending-domains", json={"domain": "acme.io"}).json()
    client_b, _ = make_client("bob@rival.io", "Rival")
    assert client_b.post("/api/v1/sending-domains", json={"domain": "acme.io"}).status_code == 409
    row = db.get(SendingDomain, uuid.UUID(d["id"]))
    row.created_at = datetime.now(UTC) - timedelta(hours=73)
    db.commit()
    deleted = resend.delete(f"{RESEND}/domains/dom_a").mock(return_value=httpx.Response(200, json={"deleted": True}))
    r = client_b.post("/api/v1/sending-domains", json={"domain": "acme.io"})
    assert r.status_code == 201 and deleted.called
    assert db.query(AuditLog).filter_by(action="sending_domain.claim_expired").count() == 1


def test_only_admins_manage_domains(client, user_a, make_client, db):
    d = client.post("/api/v1/sending-domains", json={"domain": "acmeco.io"}).json()
    r = client.post("/api/v1/workspace/members/invite", json={"email": "mem@acmeco.io", "role": "member"})
    token = r.json()["dev_invite_link"].split("token=")[1]
    member, _ = make_client("mem@acmeco.io", "Mem Co")
    assert member.post("/api/v1/auth/accept-invite", json={"token": token}).status_code == 200
    member.headers["X-Workspace-Id"] = user_a["workspaces"][0]["id"]
    assert member.get("/api/v1/sending-domains").status_code == 200
    assert member.post("/api/v1/sending-domains", json={"domain": "other.io"}).status_code == 403
    assert member.delete(f"/api/v1/sending-domains/{d['id']}").status_code == 403
    assert member.post(f"/api/v1/sending-domains/{d['id']}/refresh").status_code == 403


# ---------------- enforcement immediately before sending ----------------

@pytest.mark.parametrize("status,provider,simulated,transport_name", [
    ("pending", "ses", False, "ses"), ("failed", "ses", False, "ses"), ("suspended", "ses", False, "ses"),
    ("verified", "resend", False, "ses"),  # verified with a different transport
    ("verified", "dev_sink", True, "ses"),  # simulated verification can't send for real
])
def test_unusable_domain_blocks_send(db, user_a, monkeypatch, status, provider, simulated, transport_name):
    ws = _ws_id(user_a)
    d = add_verified_domain(db, ws, "acme.io", provider=provider)
    d.status, d.simulated = status, simulated
    db.commit()
    transport = RecordingTransport(name=transport_name)
    monkeypatch.setattr(campaign_svc, "get_transport", lambda: transport)
    _campaign_ready_to_send(db, ws, "alice@acme.io")
    assert campaign_svc.dispatch_due(db)["deferred"] == 1 and transport.sent == []
    msg = db.query(EmailMessage).one()
    assert msg.status == "approved" and msg.attempts == 0  # untouched: will send once the domain is usable


def test_suspension_takes_effect_mid_campaign_and_is_audited(db, user_a, monkeypatch):
    ws = _ws_id(user_a)
    d = add_verified_domain(db, ws, "acme.io", provider="ses")
    d.simulated = False
    db.commit()
    transport = RecordingTransport(name="ses")
    monkeypatch.setattr(campaign_svc, "get_transport", lambda: transport)
    first = _campaign_ready_to_send(db, ws, "alice@acme.io")
    assert campaign_svc.dispatch_due(db)["sent"] == 1 and transport.sent == [first]

    svc.set_suspended(db, d, True, "complaint rate 0.6%")
    db.commit()
    _campaign_ready_to_send(db, ws, "alice@acme.io")
    assert campaign_svc.dispatch_due(db)["deferred"] == 1 and transport.sent == [first]
    entry = db.query(AuditLog).filter_by(action="sending_domain.suspended").one()
    assert entry.meta["reason"] == "complaint rate 0.6%" and entry.organization_id


def test_launch_blocked_until_domain_verified(client, user_a, db):
    d = add_verified_domain(db, _ws_id(user_a), "acmeco.io")
    client.patch("/api/v1/workspace", json={"sender_email": "alice@acmeco.io"})
    d.status = "pending"
    db.commit()
    camp = client.post("/api/v1/campaigns", json={"name": "x"}).json()
    gaps = client.get(f"/api/v1/campaigns/{camp['id']}").json()["readiness"]["gaps"]
    assert any("not verified yet" in g for g in gaps)


def test_manual_reply_response_requires_authorized_sender(client, user_a, db):
    from app.services.inbox import InboundEmail, ingest

    ws = _ws_id(user_a)
    add_verified_domain(db, ws, "acmeco.io")
    client.patch("/api/v1/workspace", json={"sender_email": "alice@acmeco.io", "postal_address": "x"})
    db.add(Contact(workspace_id=ws, full_name="Pat", email="pat@shipco.com", email_status="verified"))
    db.commit()
    reply = ingest(db, InboundEmail(from_email="pat@shipco.com", subject="Hi", text="Tell me more", message_id="<r1@x>"), ws)
    db.commit()
    d = db.query(SendingDomain).one()
    d.status = "suspended"
    db.commit()
    r = client.post(f"/api/v1/inbox/{reply.id}/respond", json={"body": "Sure"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "sender_not_authorized"
    assert db.query(EmailMessage).count() == 0


def test_workspace_deletion_removes_provider_identities(client, user_a, db, resend, monkeypatch):
    from app.services import accounts

    monkeypatch.setattr(accounts, "plan_limits", lambda db, org: ("agency", {"workspaces": 5}))
    resend.post(f"{RESEND}/domains").mock(return_value=httpx.Response(200, json=_resend_domain()))
    r = client.post("/api/v1/workspace/create", json={"name": "Second"})
    second = r.json()["id"]
    client.headers["X-Workspace-Id"] = second
    client.post("/api/v1/sending-domains", json={"domain": "acme.io"})
    deleted = resend.delete(f"{RESEND}/domains/dom_1").mock(return_value=httpx.Response(503))
    assert client.post("/api/v1/workspace/delete", json={"confirm_name": "Second"}).status_code == 400
    assert db.query(SendingDomain).count() == 1  # provider failed → nothing deleted
    deleted.mock(return_value=httpx.Response(200, json={"deleted": True}))
    assert client.post("/api/v1/workspace/delete", json={"confirm_name": "Second"}).status_code == 204
    assert db.query(SendingDomain).count() == 0
    assert db.query(AuditLog).filter_by(action="sending_domain.removed").count() == 1


# ---------------- domain hierarchy, platform reservation, claim retention, operator CLI ----------------

def test_subdomain_or_parent_of_another_workspaces_domain_is_refused(client, user_a, make_client, db):
    assert client.post("/api/v1/sending-domains", json={"domain": "acmeco.io"}).status_code == 201
    assert client.post("/api/v1/sending-domains", json={"domain": "mail.acmeco.io"}).status_code == 201  # own: fine
    client_b, _ = make_client("bob@rival.io", "Rival")
    for d in ("x.acmeco.io", "deep.mail.acmeco.io"):
        r = client_b.post("/api/v1/sending-domains", json={"domain": d})
        assert r.status_code == 409 and r.json()["detail"]["code"] == "domain_unavailable", d
    # Parent of another workspace's subdomain.
    client_b.post("/api/v1/sending-domains", json={"domain": "out.rival.io"})
    assert client.post("/api/v1/sending-domains", json={"domain": "rival.io"}).status_code == 409
    # Lookalikes are not related.
    assert client_b.post("/api/v1/sending-domains", json={"domain": "notacmeco.io"}).status_code == 201


def test_platform_domain_and_relatives_are_reserved(client, user_a, monkeypatch):
    monkeypatch.setattr(settings, "message_id_domain", "mail.platform.com")
    monkeypatch.setattr(settings, "reserved_sending_domains", "notify.other.com")
    for d in ("platform.com", "mail.platform.com", "x.platform.com", "other.com", "a.notify.other.com"):
        assert client.post("/api/v1/sending-domains", json={"domain": d}).status_code == 409, d


def test_previously_verified_domain_that_failed_is_not_taken_over(client, user_a, make_client, db):
    d = client.post("/api/v1/sending-domains", json={"domain": "acmeco.io"}).json()
    row = db.get(SendingDomain, uuid.UUID(d["id"]))
    row.status, row.created_at = "failed", datetime.now(UTC) - timedelta(days=90)  # DNS outage on an old domain
    db.commit()
    client_b, _ = make_client("bob@rival.io", "Rival")
    assert client_b.post("/api/v1/sending-domains", json={"domain": "acmeco.io"}).status_code == 409
    assert db.query(SendingDomain).one().workspace_id == _ws_id(user_a)


def test_ses_inherited_verification_without_own_dkim_is_not_verified():
    ses, stub = _ses()
    stub.add_response("get_email_identity", {"IdentityType": "DOMAIN", "VerificationStatus": "SUCCESS",
                      "VerifiedForSendingStatus": True, "DkimAttributes": {"Status": "PENDING", "Tokens": ["t1"]}},
                      {"EmailIdentity": "x.acme.io"})
    with stub:
        assert not ses.get("x.acme.io", "x.acme.io").verified


def test_operator_cli_suspends_and_unsuspends_with_audit(client, user_a, db, capsys):
    from app import cli

    client.post("/api/v1/sending-domains", json={"domain": "acmeco.io"})
    assert cli.main(["domains", "suspend", "AcmeCo.io", "--reason", "abuse report"]) == 0
    db.expire_all()
    assert db.query(SendingDomain).one().status == "suspended"
    with pytest.raises(svc.SenderNotAuthorized):
        svc.authorize_sender(db, _ws_id(user_a), "a@acmeco.io", "dev_sink")
    # A customer refresh can't lift a suspension.
    d = db.query(SendingDomain).one()
    assert client.post(f"/api/v1/sending-domains/{d.id}/refresh").json()["status"] == "suspended"
    assert cli.main(["domains", "unsuspend", "acmeco.io", "--reason", "cleared"]) == 0
    db.expire_all()
    assert db.query(SendingDomain).one().status == "verified"
    actions = [a.action for a in db.query(AuditLog).all()]
    assert "sending_domain.suspended" in actions and "sending_domain.unsuspended" in actions
    assert cli.main(["domains", "suspend", "missing.io", "--reason", "x"]) == 1
