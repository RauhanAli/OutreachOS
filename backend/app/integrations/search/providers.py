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
        log.warning("search_failed", error=str(exc))
    return []


def search_configured(keys: dict | None = None) -> bool:
    keys = keys or {}
    return bool(keys.get("brave") or keys.get("tavily") or settings.brave_search_api_key or settings.tavily_api_key)
