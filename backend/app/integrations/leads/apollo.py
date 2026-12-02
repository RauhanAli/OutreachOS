"""Apollo.io adapter (licensed B2B data).

Flow: People API Search (`/api/v1/mixed_people/api_search`, no credits, returns ids + obfuscated names, no
emails) → Bulk People Enrichment (`/api/v1/people/bulk_match`, ≤10 per call, consumes credits) for the
selected people. Only `high`/`medium` confidence matches are kept.
Docs: https://docs.apollo.io/reference/people-api-search, https://docs.apollo.io/reference/bulk-people-enrichment
"""

import time

import httpx

from app.integrations.leads.base import (
    CompanyRecord,
    ContactRecord,
    DiscoveryResult,
    LeadProvider,
    ProviderError,
    SearchFilters,
)

BASE = "https://api.apollo.io/api/v1"
SIZE_TO_RANGE = {"1-10": "1,10", "11-50": "11,50", "51-200": "51,200", "201-500": "201,500", "501-1000": "501,1000",
                 "1001-5000": "1001,5000", "5001-10000": "5001,10000", "10001+": "10001,1000000"}
APOLLO_SENIORITIES = {"owner", "founder", "c_suite", "partner", "vp", "head", "director", "manager", "senior", "entry", "intern"}


def apollo_location(country: str) -> str:
    """ICPs store ISO 3166-1 alpha-2 codes; Apollo's location filters match place names ("united states"), so a bare
    "US" would not filter by country. Unknown codes pass through unchanged."""
    from app.services.scoring import COUNTRY_NAMES

    names = COUNTRY_NAMES.get(country.strip().upper())
    return names[0] if names else country


def map_email_status(status: str | None, email: str | None) -> str:
    if not email:
        return "unavailable"
    s = (status or "").lower()
    if s == "verified":
        return "verified"
    if s in ("guessed", "extrapolated"):
        return "guessed"
    if s in ("invalid", "bounced"):
        return "invalid"
    return "unverified"


class ApolloProvider(LeadProvider):
    name = "apollo"
    label = "Apollo.io"
    required_credentials = ("api_key",)

    def __init__(self, api_key: str, client: httpx.Client | None = None, *, platform_key: bool = True):
        self.api_key = api_key
        self.client = client or httpx.Client(timeout=30)
        self.platform_key = platform_key  # False: the workspace's own key (its failures are not platform alerts)

    def _fail(self, message: str, kind: str, operation: str) -> ProviderError:
        from app.services.monitoring import record_provider_failure

        record_provider_failure("apollo", operation, kind if self.platform_key or kind == "transient" else "tenant")
        return ProviderError(message)

    def _post(self, path: str, *, params=None, json=None) -> dict:
        op = path.strip("/").replace("/", "_")
        for attempt in range(3):
            try:
                r = self.client.post(f"{BASE}{path}", params=params, json=json,
                                     headers={"x-api-key": self.api_key, "Cache-Control": "no-cache"})
            except httpx.TimeoutException as exc:
                raise self._fail("Apollo timed out. Please try again.", "transient", op) from exc
            except httpx.HTTPError as exc:
                raise self._fail(f"Apollo unreachable: {type(exc).__name__}", "transient", op) from exc
            if r.status_code in (429, 502, 503, 504) and attempt < 2:
                time.sleep(min(float(r.headers.get("retry-after", 2 ** attempt)), 30))
                continue
            if r.status_code == 401:
                raise self._fail("Apollo rejected the API key", "auth", op)
            if r.status_code == 403:
                raise self._fail("This Apollo key/plan is not permitted to use this endpoint", "config", op)
            if r.status_code == 422:
                raise self._fail(f"Apollo rejected the filters: {r.text[:300]}", "rejected", op)
            if r.status_code == 429:
                raise self._fail("Apollo rate limit exceeded", "transient", op)
            if r.status_code >= 500:
                raise self._fail(f"Apollo error {r.status_code}", "transient", op)
            if r.status_code >= 400:
                raise self._fail(f"Apollo error {r.status_code}", "rejected", op)
            return r.json()
        raise self._fail("Apollo rate limit exceeded", "transient", op)

    def verify(self) -> None:
        self._post("/mixed_people/api_search", params={"per_page": 1, "page": 1})

    def search(self, filters: SearchFilters) -> DiscoveryResult:
        params: list[tuple[str, str | int]] = [("per_page", min(100, max(10, filters.max_contacts * 2))), ("page", 1)]
        params += [("person_titles[]", t) for t in filters.job_titles]
        params += [("person_seniorities[]", s) for s in filters.seniorities if s in APOLLO_SENIORITIES]
        params += [("organization_locations[]", apollo_location(c)) for c in filters.countries]
        params += [("organization_num_employees_ranges[]", SIZE_TO_RANGE[s]) for s in filters.company_sizes if s in SIZE_TO_RANGE]
        kw = " ".join(filters.keywords + filters.industries).strip()
        if kw:
            params.append(("q_keywords", kw[:200]))
        data = self._post("/mixed_people/api_search", params=params)
        candidates = [p for p in data.get("people", []) if p.get("id") and p.get("has_email") is not False]
        ids = [p["id"] for p in candidates][: filters.max_contacts]

        contacts: list[ContactRecord] = []
        companies: dict[str, CompanyRecord] = {}
        credits = 0
        for i in range(0, len(ids), 10):
            batch = ids[i:i + 10]
            res = self._post("/people/bulk_match", params={"reveal_personal_emails": "false"},
                             json={"details": [{"id": pid} for pid in batch]})
            credits += int(res.get("credits_consumed") or 0)
            for m in res.get("matches") or []:
                if not m or m.get("match_confidence") in ("low", "none"):
                    continue
                contacts.append(self._contact(m, companies))
        return DiscoveryResult(contacts=contacts, companies=list(companies.values()), credits_used=credits,
                               notes=[f"{data.get('total_entries', 0)} people matched the filters at Apollo"])

    @staticmethod
    def _company(org: dict) -> CompanyRecord:
        mapping = {"name": org.get("name"), "domain": org.get("primary_domain"), "website": org.get("website_url"),
                   "description": org.get("short_description"), "industry": org.get("industry"),
                   "employee_count": org.get("estimated_num_employees"), "country": org.get("country"),
                   "city": org.get("city"), "annual_revenue_usd": org.get("annual_revenue"),
                   "linkedin_url": org.get("linkedin_url")}
        rev = mapping["annual_revenue_usd"]
        mapping["annual_revenue_usd"] = int(rev) if isinstance(rev, int | float) and rev < 2**31 else None
        return CompanyRecord(provider="apollo", ref=org.get("id"), fields=[k for k, v in mapping.items() if v],
                             **{k: v for k, v in mapping.items() if k != "name"}, name=mapping["name"] or "Unknown company")

    def _contact(self, m: dict, companies: dict[str, CompanyRecord]) -> ContactRecord:
        org = m.get("organization") or {}
        company = None
        if org:
            key = org.get("id") or org.get("primary_domain") or org.get("name")
            company = companies.get(key) or self._company(org)
            companies[key] = company
        email = (m.get("email") or "").strip().lower() or None
        if email and ("email_not_unlocked" in email or "@domain.com" in email):
            email = None  # Apollo placeholder, not an address
        depts = m.get("departments") or []
        return ContactRecord(
            provider="apollo", ref=m.get("id"), full_name=m.get("name") or f"{m.get('first_name', '')} {m.get('last_name', '')}".strip(),
            first_name=m.get("first_name"), last_name=m.get("last_name"), title=m.get("title"), seniority=m.get("seniority"),
            department=depts[0] if depts else None, email=email, email_status=map_email_status(m.get("email_status"), email),
            linkedin_url=m.get("linkedin_url"), country=m.get("country"), city=m.get("city"), company=company,
        )
