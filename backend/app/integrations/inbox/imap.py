"""IMAP inbox polling (works with Google Workspace / Microsoft 365 app passwords and any IMAP server).
Only new messages since the stored UID are fetched; read-only (messages are not flagged or deleted)."""

import email
import imaplib
from datetime import UTC, datetime
from email import policy
from email.utils import parsedate_to_datetime

from app.integrations.inbox.parse import to_inbound
from app.services.inbox import InboundEmail


class InboxError(Exception):
    pass


def fetch_new(host: str, port: int, username: str, password: str, last_uid: int, mailbox: str = "INBOX",
              limit: int = 200) -> tuple[list[InboundEmail], int]:
    try:
        conn = imaplib.IMAP4_SSL(host, port, timeout=30)
    except (OSError, imaplib.IMAP4.error) as exc:
        raise InboxError(f"Cannot connect to {host}:{port}: {exc}") from exc
    try:
        try:
            conn.login(username, password)
        except imaplib.IMAP4.error as exc:
            raise InboxError("IMAP login failed — check username/app password") from exc
        conn.select(mailbox, readonly=True)
        typ, data = conn.uid("search", None, f"UID {last_uid + 1}:*")
        if typ != "OK":
            raise InboxError("IMAP search failed")
        uids = [int(u) for u in (data[0] or b"").split() if int(u) > last_uid][:limit]
        out: list[InboundEmail] = []
        max_uid = last_uid
        for uid in uids:
            typ, msg_data = conn.uid("fetch", str(uid), "(BODY.PEEK[])")
            if typ != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                continue
            msg = email.message_from_bytes(msg_data[0][1], policy=policy.default)
            inbound = to_inbound(msg, source="imap")
            if inbound:
                out.append(inbound)
            max_uid = max(max_uid, uid)
        return out, max_uid
    finally:
        try:
            conn.logout()
        except Exception:  # noqa: BLE001
            pass


def _date(msg) -> datetime:
    try:
        return parsedate_to_datetime(msg["Date"]).astimezone(UTC)
    except (TypeError, ValueError):
        return datetime.now(UTC)
