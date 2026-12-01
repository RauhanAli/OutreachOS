"""SSRF-safe website fetching and text extraction.

Defences:
- http/https only, default ports only (80/443), no credentials in URLs;
- hostname resolved once; every resolved address must be globally routable (no private, loopback,
  link-local, multicast, reserved, or cloud-metadata ranges);
- the connection is pinned to the validated IP (Host header + TLS SNI keep the real hostname), so a
  DNS-rebinding answer between check and connect cannot redirect the request;
- redirects are followed manually and each hop is re-validated; at most 5 hops;
- response size and time are capped; only HTML/plain text is accepted;
- robots.txt is honoured for our user agent.
"""

import ipaddress
import re
import socket
import urllib.robotparser
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from app.core.config import settings

USER_AGENT = "OutreachOSBot/1.0 (+https://outreachos.app/bot; business research)"
MAX_REDIRECTS = 5


class FetchError(Exception):
    pass


@dataclass
class Page:
    url: str
    final_url: str
    title: str
    description: str
    headings: list[str]
    text: str
    links: list[tuple[str, str]]  # (absolute url, anchor text)
    fetched_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


def normalize_url(url: str) -> str:
    url = url.strip()
    scheme = re.match(r"^([a-z][a-z0-9+.-]*):", url, re.I)
    if scheme and scheme.group(1).lower() not in ("http", "https") and "://" in url[: scheme.end() + 2]:
        raise FetchError("Only http(s) URLs are allowed")
    if scheme and scheme.group(1).lower() in ("file", "javascript", "data", "mailto"):
        raise FetchError("Only http(s) URLs are allowed")
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    parts = urlsplit(url)
    if parts.scheme.lower() not in ("http", "https"):
        raise FetchError("Only http(s) URLs are allowed")
    if parts.username or parts.password:
        raise FetchError("URLs with credentials are not allowed")
    if not parts.hostname:
        raise FetchError("Invalid URL")
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, ""))


def resolve_public_ip(host: str, port: int) -> str:
    """Resolve `host` and return one address, refusing if ANY resolved address is not globally routable.
    Shared by every outbound connection to a user-supplied host (website fetching, IMAP)."""
    return _resolve_public(host, port)


def _resolve_public(host: str, port: int) -> str:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise FetchError(f"Could not resolve {host}") from exc
    addrs = {info[4][0] for info in infos}
    if not addrs:
        raise FetchError(f"Could not resolve {host}")
    for a in addrs:
        ip = ipaddress.ip_address(a.split("%")[0])
        if not ip.is_global or ip.is_multicast or (ip.version == 6 and ip.ipv4_mapped and not ip.ipv4_mapped.is_global):
            raise FetchError("Refusing to fetch a non-public address")
    # Prefer IPv4: lexical order puts IPv6 first for dual-stack hosts, and many hosts (containers, PaaS) have no
    # IPv6 route, which made every fetch of a dual-stack site fail with "no route to host".
    return sorted(addrs, key=lambda a: (":" in a, a))[0]


def _check_url(url: str) -> tuple[str, str, int]:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise FetchError("Only http(s) URLs are allowed")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    if port not in (80, 443):
        raise FetchError("Only default ports are allowed")
    host = parts.hostname or ""
    return host, _resolve_public(host, port), port


def _pinned_get(client: httpx.Client, url: str, max_bytes: int) -> tuple[httpx.Response, bytes]:
    host, ip, port = _check_url(url)
    parts = urlsplit(url)
    ip_host = f"[{ip}]" if ":" in ip else ip
    pinned = urlunsplit((parts.scheme, f"{ip_host}:{port}", parts.path or "/", parts.query, ""))
    req = client.build_request("GET", pinned, headers={"Host": parts.netloc, "User-Agent": USER_AGENT,
                                                        "Accept": "text/html,text/plain;q=0.9"},
                               extensions={"sni_hostname": host})
    resp = client.send(req, stream=True)
    body = b""
    try:
        if resp.status_code < 300 or resp.status_code >= 400:
            for chunk in resp.iter_bytes():
                body += chunk
                if len(body) > max_bytes:
                    break
    finally:
        resp.close()
    return resp, body[:max_bytes]


def fetch_raw(url: str, max_bytes: int | None = None) -> tuple[str, str, str]:
    """Returns (final_url, content_type, text)."""
    max_bytes = max_bytes or settings.fetch_max_bytes
    url = normalize_url(url)
    with httpx.Client(timeout=settings.fetch_timeout_seconds, follow_redirects=False, verify=True) as client:
        for _ in range(MAX_REDIRECTS + 1):
            resp, body = _pinned_get(client, url, max_bytes)
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("location")
                if not loc:
                    raise FetchError("Redirect without location")
                url = normalize_url(urljoin(url, loc))
                continue
            if resp.status_code >= 400:
                raise FetchError(f"HTTP {resp.status_code} from {urlsplit(url).hostname}")
            ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
            if ctype and ctype not in ("text/html", "application/xhtml+xml", "text/plain"):
                raise FetchError(f"Unsupported content type {ctype}")
            return url, ctype, body.decode(resp.encoding or "utf-8", errors="replace")
    raise FetchError("Too many redirects")


_robots_cache: dict[str, urllib.robotparser.RobotFileParser | None] = {}


def allowed_by_robots(url: str) -> bool:
    parts = urlsplit(url)
    origin = f"{parts.scheme}://{parts.netloc}"
    if origin not in _robots_cache:
        rp = urllib.robotparser.RobotFileParser()
        try:
            _, _, text = fetch_raw(origin + "/robots.txt", max_bytes=200_000)
            rp.parse(text.splitlines())
            _robots_cache[origin] = rp
        except FetchError:
            _robots_cache[origin] = None  # no robots.txt → allowed
    rp = _robots_cache[origin]
    return True if rp is None else rp.can_fetch(USER_AGENT, url)


_WS = re.compile(r"\s+")


def extract(url: str, html: str) -> Page:
    tree = HTMLParser(html)
    title = (tree.css_first("title").text(strip=True) if tree.css_first("title") else "")[:300]
    desc = ""
    for sel in ('meta[name="description"]', 'meta[property="og:description"]'):
        node = tree.css_first(sel)
        if node and node.attributes.get("content"):
            desc = node.attributes["content"][:500]
            break
    links: list[tuple[str, str]] = []
    for a in tree.css("a[href]"):
        href = a.attributes.get("href") or ""
        if href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        links.append((urljoin(url, href).split("#")[0], _WS.sub(" ", a.text(strip=True))[:80]))
    for tag in ("script", "style", "noscript", "svg", "iframe", "nav", "footer", "form", "template"):
        for node in tree.css(tag):
            node.decompose()
    headings = [_WS.sub(" ", h.text(strip=True))[:200] for h in tree.css("h1, h2, h3") if h.text(strip=True)][:40]
    root = tree.css_first("main") or tree.body or tree.root
    text = _WS.sub(" ", root.text(separator=" ", strip=True)) if root else ""
    return Page(url=url, final_url=url, title=title, description=desc, headings=headings, text=text[:30_000], links=links)


def fetch_page(url: str) -> Page:
    url = normalize_url(url)
    if not allowed_by_robots(url):
        raise FetchError("Disallowed by robots.txt")
    final_url, ctype, body = fetch_raw(url)
    if ctype == "text/plain":
        return Page(url=url, final_url=final_url, title="", description="", headings=[], text=_WS.sub(" ", body)[:30_000], links=[])
    page = extract(final_url, body)
    page.url = url
    return page


def same_site(a: str, b: str) -> bool:
    ha, hb = (urlsplit(a).hostname or ""), (urlsplit(b).hostname or "")
    strip = lambda h: h[4:] if h.startswith("www.") else h  # noqa: E731
    return strip(ha) == strip(hb)


def crawl_site(start_url: str, keywords: tuple[str, ...], max_pages: int = 5) -> tuple[list[Page], list[str]]:
    """Fetch the homepage plus up to max_pages-1 same-site pages whose URL/anchor matches keywords.
    Returns (pages, errors)."""
    errors: list[str] = []
    home = fetch_page(start_url)
    pages = [home]
    seen = {home.final_url.rstrip("/"), home.url.rstrip("/")}
    candidates: list[tuple[int, str]] = []
    for href, anchor in home.links:
        if not same_site(href, home.final_url) or href.rstrip("/") in seen:
            continue
        hay = (urlsplit(href).path + " " + anchor).lower()
        rank = next((i for i, k in enumerate(keywords) if k in hay), None)
        if rank is not None:
            candidates.append((rank, href))
            seen.add(href.rstrip("/"))
    for _, href in sorted(candidates)[: max_pages - 1]:
        try:
            pages.append(fetch_page(href))
        except FetchError as exc:
            errors.append(f"{href}: {exc}")
    return pages, errors
