"""Full user journey in development mode (simulated AI, demo lead data, dev email sink):
sign up → analyse website → approve profile → ICP → discover → research & qualify → campaign → drafts →
approval → compliance gate → launch → dispatch → reply → classification → opportunity → analytics."""

from datetime import UTC, datetime

from app.integrations.fetcher import Page
from app.models import EmailMessage, Reply, SuppressionEntry
from app.services.campaigns import dispatch_due


def fake_crawl(url, keywords, max_pages=5):
    return [Page(url=url, final_url=url, title="Acme Analytics | Warehouse analytics for 3PLs",
                 description="Acme Analytics helps third-party logistics providers cut picking errors with real-time analytics.",
                 headings=["Warehouse analytics", "Pick-path optimisation", "Labour forecasting"],
                 text="Acme Analytics helps third-party logistics providers cut picking errors.", links=[])], []


def _job(client, job):
    r = client.get(f"/api/v1/jobs/{job['id']}")
    assert r.status_code == 200
    return r.json()


def test_full_journey(client, user_a, db, monkeypatch):
    monkeypatch.setattr("app.services.business.crawl_site", fake_crawl)
    ws = client.get("/api/v1/workspace").json()
    assert ws["ai_mode"] == "simulated" and ws["demo_data_allowed"]

    # 1. Business profile
    r = client.post("/api/v1/business-profile/analyze", json={"website_url": "acme-analytics.io",
                                                             "target_market": "Logistics, Warehousing"})
    assert r.status_code == 202, r.text
    assert _job(client, r.json()["job"])["status"] == "succeeded"
    prof = client.get("/api/v1/business-profile").json()
    assert prof["status"] == "ready" and prof["simulated"] is True
    assert "third-party logistics" in prof["overview"]
    assert prof["target_industries"] == ["Logistics", "Warehousing"]
    assert client.post("/api/v1/icps/generate", json={}).status_code == 400  # must approve first
    assert client.post("/api/v1/business-profile/approve").status_code == 200

    # 2. ICP
    r = client.post("/api/v1/icps/generate", json={"count": 1})
    assert _job(client, r.json()["job"])["status"] == "succeeded"
    icp = client.get("/api/v1/icps").json()[0]
    assert icp["simulated"] and icp["status"] == "draft"
    r = client.patch(f"/api/v1/icps/{icp['id']}", json={"countries": ["US"], "job_titles": ["Head of Operations"]})
    assert r.status_code == 200
    assert client.post(f"/api/v1/icps/{icp['id']}/approve").status_code == 200

    # 3. Discovery (demo provider). Apollo is not configured in tests → clear 412.
    r = client.post("/api/v1/discovery/runs", json={"icp_id": icp["id"], "provider": "apollo"})
    assert r.status_code == 412
    r = client.post("/api/v1/discovery/runs", json={"icp_id": icp["id"], "provider": "demo", "max_contacts": 6})
    assert r.status_code == 202, r.text
    res = _job(client, r.json()["job"])
    assert res["status"] == "succeeded" and res["result"]["contacts_created"] == 6
    # Re-running the same search deduplicates.
    r = client.post("/api/v1/discovery/runs", json={"icp_id": icp["id"], "provider": "demo", "max_contacts": 6})
    res2 = _job(client, r.json()["job"])["result"]
    assert res2["contacts_created"] == 0 and res2["duplicates"] == 6
    contacts = client.get("/api/v1/contacts").json()["items"]
    assert len(contacts) == 6 and all(c["is_demo"] and c["email"].endswith(".example") for c in contacts)

    # 4. Research + qualification
    ids = [c["id"] for c in contacts]
    r = client.post("/api/v1/research", json={"contact_ids": ids})
    res = _job(client, r.json()["job"])
    assert res["status"] == "succeeded" and res["result"]["processed"] == 6, res
    detail = client.get(f"/api/v1/contacts/{ids[0]}").json()
    score = detail["scores"][0]
    assert 0 <= score["score"] <= 100 and score["status"] in ("qualified", "nurture", "disqualified")
    assert {b["basis"] for b in score["breakdown"]} == {"provider_data", "verified_evidence", "ai_assessment"}
    assert detail["research"]["signals"] and all(s["verified"] for s in detail["research"]["signals"])

    # 5. Campaign
    r = client.post("/api/v1/campaigns", json={"name": "Q1 3PL outreach", "icp_id": icp["id"], "writing_style": "consultative",
                                               "send_days": [0, 1, 2, 3, 4, 5, 6], "send_window_start": 0,
                                               "send_window_end": 24, "steps": [{"angle": "intro"}, {"delay_days": 3}]})
    assert r.status_code == 201, r.text
    camp = r.json()
    r = client.post(f"/api/v1/campaigns/{camp['id']}/enroll", json={"contact_ids": ids[:3]})
    assert r.json()["added"] == 3
    r = client.post(f"/api/v1/campaigns/{camp['id']}/draft")
    assert _job(client, r.json()["job"])["result"]["drafted"] == 3
    msgs = client.get(f"/api/v1/campaigns/{camp['id']}/messages").json()["items"]
    assert len(msgs) == 6 and all(m["status"] == "pending_approval" and m["simulated"] for m in msgs)

    # Launch gate: no approvals + no compliance info → refused with explicit gaps.
    r = client.post(f"/api/v1/campaigns/{camp['id']}/launch", json={"confirm_compliance": True})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "not_ready"
    gaps = r.json()["detail"]["details"]["gaps"]
    assert any("Postal address" in g for g in gaps) and any("approved first email" in g for g in gaps)

    r = client.post(f"/api/v1/campaigns/{camp['id']}/messages/approve", json={"message_ids": [m["id"] for m in msgs]})
    assert r.json()["approved"] == 6
    # Sender identity: an unregistered domain is refused; the dev sink "verifies" a registered one (simulated).
    r = client.patch("/api/v1/workspace", json={"sender_email": "alice@acmeco.io"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "sender_domain_not_registered"
    r = client.post("/api/v1/sending-domains", json={"domain": "acmeco.io"})
    assert r.status_code == 201 and r.json()["status"] == "verified" and r.json()["simulated"] is True
    client.patch("/api/v1/workspace", json={"sender_name": "Alice", "sender_email": "alice@acmeco.io",
                                            "postal_address": "1 Dock Rd, Rotterdam", "daily_send_limit": 2})
    r = client.post(f"/api/v1/campaigns/{camp['id']}/launch", json={"confirm_compliance": False})
    assert r.json()["detail"]["code"] == "compliance_confirmation_required"
    r = client.post(f"/api/v1/campaigns/{camp['id']}/launch", json={"confirm_compliance": True})
    assert r.status_code == 200 and r.json()["status"] == "active"
    assert client.get("/api/v1/workspace").json()["first_campaign_approved_at"]

    # 6. Dispatch: workspace daily limit is 2 → exactly 2 sent now, the third deferred.
    stats = dispatch_due(db, now=datetime.now(UTC))
    assert stats["sent"] == 2 and stats["deferred"] == 1, stats
    sent = db.query(EmailMessage).filter(EmailMessage.sent_at.isnot(None)).all()
    assert all(m.simulated and m.transport == "dev_sink" and m.message_id_header for m in sent)
    # Idempotent: running again sends nothing new.
    assert dispatch_due(db, now=datetime.now(UTC))["sent"] == 0

    # 7. Reply → classification → opportunity, sequence stopped
    target = sent[0]
    r = client.post("/api/v1/inbox/simulate", json={"message_id": str(target.id),
                                                    "body": "Sounds interesting — can we schedule a call next Tuesday?"})
    assert r.status_code == 201, r.text
    reply = db.query(Reply).one()
    db.refresh(reply)
    assert reply.category == "meeting_requested" and reply.requires_review  # nothing auto-sent by default
    opps = client.get("/api/v1/opportunities").json()["items"]
    assert len(opps) == 1 and opps[0]["stage"] == "new" and opps[0]["meeting_status"] == "requested"
    follow_up = db.query(EmailMessage).filter_by(enrollment_id=target.enrollment_id, step_number=2).one()
    assert follow_up.status == "cancelled"

    # Respond (human-approved) through the dev sink
    r = client.post(f"/api/v1/inbox/{reply.id}/respond", json={"body": "Tuesday 2pm works — sending an invite."})
    assert r.status_code == 200 and r.json()["simulated"] is True

    # 8. Unsubscribe reply → immediate suppression by rule
    other = sent[1]
    client.post("/api/v1/inbox/simulate", json={"message_id": str(other.id), "body": "Please remove me from your list."})
    assert db.query(SuppressionEntry).filter_by(email=other.to_email).count() == 1
    unsub = db.query(Reply).filter_by(from_email=other.to_email).one()
    assert unsub.category == "unsubscribe" and unsub.classification_basis == "rule"

    # 9. Analytics: simulated activity is excluded from measured metrics.
    a = client.get("/api/v1/analytics/overview").json()
    assert a["metrics"]["emails_sent"]["value"] == 0 and a["metrics"]["emails_sent"]["kind"] == "measured"
    assert a["simulated_activity"]["emails_sent"] >= 2
    assert a["metrics"]["cost_per_qualified_lead_usd"]["kind"] == "estimate"
    setup = client.get("/api/v1/analytics/setup").json()
    assert all(s["done"] for s in setup["steps"])
