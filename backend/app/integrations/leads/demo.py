"""DEVELOPMENT-ONLY demo provider.

Generates obviously fictional companies and people on the reserved `.example` TLD (RFC 2606), so demo
records can never be mistaken for, or delivered to, real prospects. Every record is stored with
`is_demo=True` and badged in the UI. Disabled unless APP_ENV is development/test or ALLOW_DEMO_DATA=true.
"""

import hashlib
import random

from app.integrations.leads.base import (
    CompanyRecord,
    ContactRecord,
    DiscoveryResult,
    LeadProvider,
    SearchFilters,
)

_PREFIX = ["Northwind", "Bluefin", "Kestrel", "Juniper", "Halcyon", "Ironbark", "Lumen", "Meridian", "Quarry", "Saltmarsh",
           "Tamarack", "Verdant", "Wrenfield", "Copperline", "Driftwood", "Foxglove", "Granite", "Harbor", "Larkspur", "Oakhaven"]
_SUFFIX = ["Labs", "Logistics", "Health", "Systems", "Analytics", "Works", "Partners", "Group", "Studio", "Supply"]
_FIRST = ["Avery", "Jordan", "Morgan", "Riley", "Casey", "Quinn", "Taylor", "Rowan", "Emerson", "Sasha", "Kai", "Noor"]
_LAST = ["Demo", "Sample", "Fixture", "Example", "Placeholder", "Testcase"]
_SIZES = {"1-10": 8, "11-50": 35, "51-200": 120, "201-500": 320, "501-1000": 700, "1001-5000": 2400, "5001-10000": 7000, "10001+": 15000}


class DemoProvider(LeadProvider):
    name = "demo"
    label = "Demo data (development only)"
    is_demo = True

    def search(self, filters: SearchFilters) -> DiscoveryResult:
        seed = hashlib.sha256(repr(sorted(vars(filters).items())).encode()).hexdigest()
        rng = random.Random(seed)
        industries = filters.industries or ["Computer Software"]
        titles = filters.job_titles or ["Head of Operations"]
        countries = filters.countries or ["US"]
        sizes = filters.company_sizes or ["51-200"]
        n_companies = max(1, min(10, filters.max_contacts // 2))
        companies, contacts = [], []
        names = rng.sample([f"{p} {s}" for p in _PREFIX for s in _SUFFIX], n_companies)
        for name in names:
            slug = name.lower().replace(" ", "")
            size = rng.choice(sizes)
            c = CompanyRecord(
                provider="demo", ref=f"demo-co-{slug}", name=f"{name} (Demo)", domain=f"{slug}.example",
                website=f"https://{slug}.example", industry=rng.choice(industries), employee_count=_SIZES.get(size, 100),
                country=rng.choice(countries), description="Fictional company generated for development and demos.",
                fields=["name", "domain", "industry", "employee_count", "country"],
            )
            companies.append(c)
            for _ in range(2):
                if len(contacts) >= filters.max_contacts:
                    break
                first, last = rng.choice(_FIRST), rng.choice(_LAST)
                contacts.append(ContactRecord(
                    provider="demo", ref=f"demo-p-{slug}-{first.lower()}-{last.lower()}", full_name=f"{first} {last}",
                    first_name=first, last_name=last, title=rng.choice(titles), seniority="head",
                    email=f"{first.lower()}.{last.lower()}@{slug}.example", email_status="demo", company=c,
                    country=c.country,
                ))
        return DiscoveryResult(contacts=contacts, companies=companies, notes=["Demo data — fictional records"])
