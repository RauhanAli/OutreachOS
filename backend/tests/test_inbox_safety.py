"""IMAP integration safety: no internal-network access, and no importing of unrelated mailbox history."""

import uuid

import pytest

from app.integrations.inbox import imap
from app.models import Contact, Integration, Reply
from app.services.inbox import InboundEmail, ingest
from app.workers import tasks


@pytest.mark.parametrize("host,port", [("127.0.0.1", 993), ("localhost", 993), ("10.0.0.5", 993),
                                       ("169.254.169.254", 993), ("imap.gmail.com", 6379), ("imap.gmail.com", 143)])
def test_imap_server_must_be_public_imaps(host, port):
    with pytest.raises(imap.InboxError):
        imap.validate_server(host, port)


def test_connect_rejects_internal_host_without_leaking_details(client, user_a):
    r = client.put("/api/v1/integrations/imap", json={"secrets": {"password": "x"},
                                                      "config": {"host": "127.0.0.1", "port": 993, "username": "u"}})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "error" and "not a reachable public mail server" in body["last_error"]


def _email(sender: str, **kw) -> InboundEmail:
    return InboundEmail(from_email=sender, subject="Hello", text="Some text", message_id=f"<{uuid.uuid4().hex}@x>",
                        source="imap", **kw)


def test_unrelated_mail_is_not_ingested(db, user_a):
    ws_id = uuid.UUID(user_a["workspaces"][0]["id"])
    db.add(Contact(workspace_id=ws_id, full_name="Known Prospect", email="known@prospect.com", email_status="verified"))
    db.commit()
    assert ingest(db, _email("Newsletter <news@shop.example>"), workspace_id=ws_id) is None
    reply = ingest(db, _email("Known Prospect <known@prospect.com>"), workspace_id=ws_id)
    assert reply is not None and reply.contact_id is not None
    db.commit()
    assert db.query(Reply).count() == 1


def test_first_poll_starts_at_newest_message(db, user_a, monkeypatch):
    ws_id = uuid.UUID(user_a["workspaces"][0]["id"])
    from app.core.security import encrypt_secret

    db.add(Integration(workspace_id=ws_id, provider="imap", kind="inbox", enabled=True, cursor={},
                       config={"host": "imap.example.com", "port": 993, "username": "u"},
                       secret_encrypted=encrypt_secret('{"password": "p"}')))
    db.commit()
    fetched = []
    monkeypatch.setattr(imap, "current_max_uid", lambda *a, **k: 4242)
    monkeypatch.setattr(imap, "fetch_new", lambda *a, **k: fetched.append(a) or ([], a[4]))

    tasks.poll_inboxes()
    db.expire_all()
    assert db.query(Integration).one().cursor["last_uid"] == 4242 and fetched == []  # history not imported

    tasks.poll_inboxes()
    assert fetched and fetched[0][4] == 4242  # later polls continue from the cursor


def test_resolver_prefers_ipv4_on_dual_stack_hosts(monkeypatch):
    """Regression: lexical sort picked IPv6 for e.g. 74.125.x.x vs 2a00:..., failing on hosts without IPv6 routes."""
    import socket

    from app.integrations import fetcher

    infos = [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2a00:1450:400c:c0b::6c", 993, 0, 0)),
             (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("74.125.140.108", 993))]
    monkeypatch.setattr(fetcher.socket, "getaddrinfo", lambda *a, **k: infos)
    assert fetcher.resolve_public_ip("imap.gmail.com", 993) == "74.125.140.108"
