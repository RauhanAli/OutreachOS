"""Web search adapters used by the research agent (optional). Results become `search` sources whose
snippets can be quoted as evidence."""

from dataclasses import dataclass

import httpx

from app.core.config import settings
from app.core.logging import log


@dataclass
class SearchHit:
    url: str
    title: str
    snippet: str


def brave_search(api_key: str, query: str, count: int = 5) -> list[SearchHit]:
    r = httpx.get("https://api.search.brave.com/res/v1/web/search", params={"q": query, "count": count},
                  headers={"X-Subscription-Token": api_key, "Accept": "application/json"}, timeout=15)
    r.raise_for_status()
    results = (r.json().get("web") or {}).get("results") or []
    return [SearchHit(url=x.get("url", ""), title=x.get("title", ""), snippet=x.get("description", "")) for x in results]


def tavily_search(api_key: str, query: str, count: int = 5) -> list[SearchHit]:
    r = httpx.post("https://api.tavily.com/search", json={"query": query, "max_results": count, "search_depth": "basic"},
                   headers={"Authorization": f"Bearer {api_key}"}, timeout=20)
    r.raise_for_status()
    return [SearchHit(url=x.get("url", ""), title=x.get("title", ""), snippet=x.get("content", ""))
            for x in r.json().get("results", [])]


def _failure_kind(exc: httpx.HTTPError, status: int | None) -> str:
    """Brave reports an invalid key as 422 SUBSCRIPTION_TOKEN_INVALID with meta.component "authentication" (seen
    live 2026-12-02), not 401/403, so the status code alone would call a revoked platform key a bad request."""
    if status in (401, 403):
        return "auth"
    if status is None or status == 429 or status >= 500:
        return "transient"
    try:
        err = (exc.response.json() or {}).get("error") or {}
    except (ValueError, AttributeError):
        err = {}
    if isinstance(err, dict) and ((err.get("meta") or {}).get("component") == "authentication"
                                  or "TOKEN" in str(err.get("code") or "")):
        return "auth"
    return "rejected"


def search_web(query: str, count: int = 5, keys: dict | None = None) -> list[SearchHit]:
    keys = keys or {}
    brave = keys.get("brave") or settings.brave_search_api_key
    tavily = keys.get("tavily") or settings.tavily_api_key
    try:
        if brave:
            return brave_search(brave, query, count)
        if tavily:
            return tavily_search(tavily, query, count)
    except httpx.HTTPError as exc:
        from app.services.monitoring import record_provider_failure

        status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
        kind = _failure_kind(exc, status)
        platform = not (keys.get("brave") or keys.get("tavily"))
        record_provider_failure("brave" if brave else "tavily", "search", kind if platform or kind == "transient" else "tenant")
        log.warning("search_failed", error=str(exc)[:200], status=status)
    return []


def search_configured(keys: dict | None = None) -> bool:
    keys = keys or {}
    return bool(keys.get("brave") or keys.get("tavily") or settings.brave_search_api_key or settings.tavily_api_key)
