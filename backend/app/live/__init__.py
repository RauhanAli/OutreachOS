"""Live integration checks against real provider APIs (B6).

    python -m app.live                         # every provider with credentials; free checks only
    python -m app.live anthropic stripe --spend  # include checks that cost money (an AI call, a search query)
    python -m app.live --list

Rules:
- A provider without credentials is reported `not_run`, never `passed`.
- Checks that spend money or credits run only with `--spend`.
- No check sends email to anyone. Domain and delivery checks are separate, explicit commands
  (`python -m app.live domain ...`) and only send to provider test addresses or LIVE_TEST_RECIPIENTS.
- Stripe checks refuse to run with a live-mode key.
- Results are written to docs/live-results/<timestamp>.json with secrets redacted, so they can be committed as
  evidence. Status meanings: passed (a real request behaved as expected), failed, not_run (no credentials /
  needs --spend / not applicable), manual (needs a human step, see detail).
"""

import json
import time
import traceback
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

RESULTS_DIR = Path(__file__).resolve().parents[3] / "docs" / "live-results"


@dataclass
class Result:
    provider: str
    check: str
    status: str  # passed | failed | not_run | manual
    detail: str = ""
    evidence: dict = field(default_factory=dict)
    ms: int | None = None
    at: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))


class Skip(Exception):
    """Raise inside a check to report it `not_run` with a reason."""


class Manual(Exception):
    """Raise inside a check to report it `manual` (needs a human step)."""


@dataclass
class Check:
    provider: str
    name: str
    fn: Callable[[], dict | None]
    spends: bool = False


REGISTRY: list[Check] = []


def check(provider: str, name: str, *, spends: bool = False):
    def deco(fn):
        REGISTRY.append(Check(provider, name, fn, spends))
        return fn
    return deco


SECRET_HINTS = ("key", "secret", "token", "authorization", "password", "signature")


def redact(value):
    if isinstance(value, dict):
        return {k: ("[redacted]" if any(h in k.lower() for h in SECRET_HINTS) and k.lower() not in
                    ("tokens", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens") else redact(v))
                for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str):
        for prefix in ("sk-ant-", "sk_test_", "sk_live_", "rk_test_", "re_", "whsec_", "AKIA"):
            if prefix in value:
                i = value.index(prefix)
                value = value[:i] + prefix + "[redacted]"
        return value
    return value


def run(providers: list[str] | None, spend: bool) -> list[Result]:
    results = []
    for c in REGISTRY:
        if providers and c.provider not in providers:
            continue
        if c.spends and not spend:
            results.append(Result(c.provider, c.name, "not_run", "Costs money or credits: re-run with --spend."))
            continue
        started = time.perf_counter()
        try:
            evidence = c.fn() or {}
            results.append(Result(c.provider, c.name, "passed", evidence.pop("detail", ""), redact(evidence),
                                  int((time.perf_counter() - started) * 1000)))
        except Skip as exc:
            results.append(Result(c.provider, c.name, "not_run", str(exc)))
        except Manual as exc:
            results.append(Result(c.provider, c.name, "manual", str(exc)))
        except Exception as exc:  # noqa: BLE001 - a failed check is a result, not a crash
            results.append(Result(c.provider, c.name, "failed", redact(f"{type(exc).__name__}: {exc}")[:500],
                                  {"trace": redact(traceback.format_exc().splitlines()[-3:])},
                                  int((time.perf_counter() - started) * 1000)))
    return results


def write(results: list[Result], label: str = "providers") -> Path:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = RESULTS_DIR / f"{stamp}-{label}.json"
    from app.core.config import settings

    path.write_text(json.dumps({"generated_at": stamp, "app_env": settings.app_env,
                                "results": [asdict(r) for r in results]}, indent=2, default=str) + "\n")
    return path
