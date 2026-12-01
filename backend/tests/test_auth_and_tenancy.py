"""Authentication, session rotation, roles and — most importantly — tenant isolation."""

from app.models import Contact


def test_register_login_me(client, user_a):
    assert user_a["user"]["email"] == "alice@acmeco.io"
    assert len(user_a["workspaces"]) == 1 and user_a["workspaces"][0]["role"] == "owner"
    r = client.get("/api/v1/auth/me")
    assert r.status_code == 200
    client.cookies.clear()
    assert client.get("/api/v1/auth/me").status_code == 401
    r = client.post("/api/v1/auth/login", json={"email": "ALICE@acmeco.io", "password": "CorrectHorse9Battery"})
    assert r.status_code == 200


def test_login_wrong_password_and_duplicate_email(client, user_a):
    r = client.post("/api/v1/auth/login", json={"email": "alice@acmeco.io", "password": "wrong-password-1A"})
    assert r.status_code == 401
    r = client.post("/api/v1/auth/register", json={"email": "alice@acmeco.io", "password": "CorrectHorse9Battery",
                                                  "full_name": "X", "company_name": "Y"})
    assert r.status_code == 409


def test_weak_password_rejected(client):
    r = client.post("/api/v1/auth/register", json={"email": "w@wco.io", "password": "alllowercase", "full_name": "W"})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "weak_password"


def test_refresh_rotation_and_reuse_detection(client, user_a):
    old_refresh = client.cookies.get("oos_refresh")
    r = client.post("/api/v1/auth/refresh")
    assert r.status_code == 200
    new_refresh = client.cookies.get("oos_refresh")
    assert new_refresh and new_refresh != old_refresh
    # Replaying the old (rotated) token is treated as theft: the whole family is revoked.
    client.cookies.clear()
    client.cookies.set("oos_refresh", old_refresh)
    assert client.post("/api/v1/auth/refresh").status_code == 401
    client.cookies.clear()
    client.cookies.set("oos_refresh", new_refresh)
    assert client.post("/api/v1/auth/refresh").status_code == 401


def test_password_reset_flow(client, user_a):
    r = client.post("/api/v1/auth/forgot-password", json={"email": "alice@acmeco.io"})
    link = r.json()["dev_reset_link"]
    token = link.split("token=")[1]
    r = client.post("/api/v1/auth/reset-password", json={"token": token, "password": "NewPassword99x"})
    assert r.status_code == 200
    assert client.post("/api/v1/auth/reset-password", json={"token": token, "password": "NewPassword99x"}).status_code == 400
    r = client.post("/api/v1/auth/login", json={"email": "alice@acmeco.io", "password": "NewPassword99x"})
    assert r.status_code == 200
    # Unknown email: same response, no link.
    r = client.post("/api/v1/auth/forgot-password", json={"email": "nobody@acmeco.io"})
    assert r.status_code == 200 and "dev_reset_link" not in r.json()


def test_workspace_isolation(client, user_a, make_client, db):
    """User B must not be able to read or touch workspace A's data in any way."""
    ws_a = user_a["workspaces"][0]["id"]
    c_b, user_b = make_client("bob@otherco.io")
    ws_b = user_b["workspaces"][0]["id"]

    db.add(Contact(workspace_id=ws_a, full_name="Secret Prospect", email="secret@prospectco.io"))
    db.commit()

    # B pointing at A's workspace id → indistinguishable from a non-existent workspace.
    c_b.headers["X-Workspace-Id"] = ws_a
    assert c_b.get("/api/v1/workspace").status_code == 404
    assert c_b.get("/api/v1/contacts").status_code == 404
    assert c_b.get("/api/v1/workspace/export").status_code == 404

    # B in its own workspace sees nothing of A's.
    c_b.headers["X-Workspace-Id"] = ws_b
    r = c_b.get("/api/v1/contacts")
    assert r.status_code == 200 and r.json()["total"] == 0
    contact_a = db.query(Contact).filter_by(workspace_id=ws_a).one()
    assert c_b.get(f"/api/v1/contacts/{contact_a.id}").status_code == 404
    assert c_b.patch(f"/api/v1/contacts/{contact_a.id}", json={"status": "qualified"}).status_code == 404
    assert c_b.delete(f"/api/v1/contacts/{contact_a.id}").status_code == 404
    db.refresh(contact_a)
    assert contact_a.status == "new"

    # Garbage workspace id
    c_b.headers["X-Workspace-Id"] = "not-a-uuid"
    assert c_b.get("/api/v1/workspace").status_code == 404


def test_invitation_and_roles(client, user_a, make_client):
    r = client.post("/api/v1/workspace/members/invite", json={"email": "carol@acmeco.io", "role": "viewer"})
    assert r.status_code == 201, r.text
    token = r.json()["dev_invite_link"].split("token=")[1]

    c_c, data_c = make_client("carol@acmeco.io", "Carol Co")
    r = c_c.post("/api/v1/auth/accept-invite", json={"token": token})
    assert r.status_code == 200
    ws_a = user_a["workspaces"][0]["id"]
    assert ws_a in [w["id"] for w in r.json()["workspaces"]]

    c_c.headers["X-Workspace-Id"] = ws_a
    assert c_c.get("/api/v1/workspace").json()["role"] == "viewer"
    # Viewers cannot change settings or invite.
    assert c_c.patch("/api/v1/workspace", json={"daily_send_limit": 10}).status_code == 403
    assert c_c.post("/api/v1/workspace/members/invite", json={"email": "d@acmeco.io"}).status_code == 403
    # Invitation token is single-use.
    assert c_c.post("/api/v1/auth/accept-invite", json={"token": token}).status_code == 400


def test_last_owner_cannot_leave(client, user_a):
    members = client.get("/api/v1/workspace/members").json()["members"]
    r = client.delete(f"/api/v1/workspace/members/{members[0]['id']}")
    assert r.status_code == 400 and r.json()["detail"]["code"] == "last_owner"


def test_settings_validation(client, user_a):
    assert client.patch("/api/v1/workspace", json={"timezone": "Mars/Base"}).status_code == 422
    assert client.patch("/api/v1/workspace", json={"auto_send_reply_categories": ["unsubscribe"]}).status_code == 422
    r = client.patch("/api/v1/workspace", json={"postal_address": "1 Main St, Springfield", "timezone": "Europe/Berlin"})
    assert r.status_code == 200 and r.json()["settings"]["timezone"] == "Europe/Berlin"


def test_scoring_weights_and_list_limits_are_validated(client, user_a):
    assert client.patch("/api/v1/workspace", json={"scoring_weights": {"industry": -50}}).status_code == 422
    assert client.patch("/api/v1/workspace", json={"scoring_weights": {"made_up": 10}}).status_code == 422
    r = client.patch("/api/v1/workspace", json={"scoring_weights": {"industry": 40}})
    assert r.status_code == 200 and r.json()["settings"]["scoring_weights"] == {"industry": 40}
    for path in ("/api/v1/workspace/audit-log?limit=-1", "/api/v1/research?limit=-1", "/api/v1/agent-runs?limit=0"):
        assert client.get(path).status_code == 422, path
