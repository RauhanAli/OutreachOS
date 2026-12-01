"""IMAP inbox polling (works with Google Workspace / Microsoft 365 app passwords and any IMAP server).
Only new messages since the stored UID are fetched; read-only (messages are not flagged or deleted)."""

import email
import imaplib
import socket
from datetime import UTC, datetime
from email import policy
from email.utils import parsedate_to_datetime

from app.integrations.inbox.parse import to_inbound
from app.services.inbox import InboundEmail


class InboxError(Exception):
    pass


ALLOWED_PORTS = (993,)  # implicit-TLS IMAP only


class _PinnedIMAP4SSL(imaplib.IMAP4_SSL):
    """IMAP over TLS to an address validated up front. The TCP connection goes to the pinned IP, while SNI and
    certificate verification still use the hostname, so a DNS-rebinding answer cannot redirect us internally."""

    def __init__(self, host: str, port: int, pinned_ip: str, **kwargs):
        self._pinned_ip = pinned_ip  # must be set before super().__init__, which connects
        super().__init__(host, port, **kwargs)

    def _create_socket(self, timeout):
        sock = socket.create_connection((self._pinned_ip, self.port), timeout)
        return self.ssl_context.wrap_socket(sock, server_hostname=self.host)


def validate_server(host: str, port: int) -> str:
    """Mailbox host/port are user-supplied: only public addresses on the IMAPS port, or this becomes a way to probe
    the platform's internal network. Returns the pinned IP."""
    from app.integrations.fetcher import FetchError, resolve_public_ip

    host = (host or "").strip().lower()
    if not host or port not in ALLOWED_PORTS:
        raise InboxError(f"Use your provider's IMAP host on port {ALLOWED_PORTS[0]} (TLS).")
    try:
        return resolve_public_ip(host, port)
    except FetchError as exc:
        raise InboxError(f"{host} is not a reachable public mail server.") from exc


def current_max_uid(host: str, port: int, username: str, password: str, mailbox: str = "INBOX") -> int:
    """Highest UID in the mailbox right now. Used as the starting cursor when a mailbox is connected, so polling picks
    up replies from that point on instead of importing the whole mailbox history."""
    _, max_uid = fetch_new(host, port, username, password, last_uid=0, mailbox=mailbox, limit=0, uids_only=True)
    return max_uid


def fetch_new(host: str, port: int, username: str, password: str, last_uid: int, mailbox: str = "INBOX",
              limit: int = 200, uids_only: bool = False) -> tuple[list[InboundEmail], int]:
    ip = validate_server(host, port)
    try:
        conn = _PinnedIMAP4SSL(host, port, ip, timeout=30)
    except (OSError, imaplib.IMAP4.error) as exc:
        raise InboxError(f"Cannot connect to {host}:{port}: {type(exc).__name__}") from exc
    try:
        try:
            conn.login(username, password)
        except imaplib.IMAP4.error as exc:
            raise InboxError("IMAP login failed — check username/app password") from exc
        conn.select(mailbox, readonly=True)
        typ, data = conn.uid("search", None, f"UID {last_uid + 1}:*")
        if typ != "OK":
            raise InboxError("IMAP search failed")
        all_uids = [int(u) for u in (data[0] or b"").split() if int(u) > last_uid]
        if uids_only:
            return [], max(all_uids, default=last_uid)
        uids = all_uids[:limit]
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
