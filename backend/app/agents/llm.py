"""Shared LLM execution for all agents.

Each agent is an `AgentSpec`: a versioned system prompt, a Pydantic output model, a renderer for the user
message, and a deterministic `simulate()` used only in development when no API key is configured.

`run_agent` records an AgentRun (prompt version, model, tokens, cost, latency, attempts, simulated flag),
calls Claude with a JSON-schema-constrained output, validates it with Pydantic, and retries once with the
validation error if the output violates constraints the API-level schema can't express.
"""

import copy
import json
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Generic, TypeVar

import anthropic
from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from app.agents.guards import UNTRUSTED_NOTICE
from app.core.config import settings
from app.core.db import SessionLocal
from app.core.errors import AppError, NotConfigured
from app.core.logging import log
from app.models import AgentRun

OutT = TypeVar("OutT", bound=BaseModel)

# USD per million tokens: (input, output, cache read). Source: Anthropic pricing, cached 2026-11.
PRICING = {
    "claude-opus-5-5": (4.0, 20.0, 0.20),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AgentError(AppError):
    code = "agent_failed"


@dataclass
class AgentSpec(Generic[OutT]):
    name: str
    prompt_version: str
    system: str
    output_model: type[OutT]
    render: Callable[[Any], str]
    simulate: Callable[[Any], OutT]
    max_tokens: int = 16000
    effort: str | None = None
    uses_untrusted_content: bool = True


@dataclass
class AgentResult(Generic[OutT]):
    output: OutT
    run: AgentRun
    simulated: bool


# --- JSON schema for structured outputs --------------------------------------------------------

_UNSUPPORTED = {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf", "minLength", "maxLength",
                "maxItems", "pattern", "default", "examples", "format", "uniqueItems"}


def output_schema(model: type[BaseModel]) -> dict:
    """Pydantic JSON schema → structured-output schema: closed objects, all fields required, and constraints
    the API doesn't enforce removed (Pydantic still enforces them on the way back)."""
    schema = copy.deepcopy(model.model_json_schema())

    def walk(node):
        if isinstance(node, dict):
            for k in list(node):
                if k in _UNSUPPORTED or (k == "minItems" and node[k] > 1):
                    node.pop(k)
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"].keys())
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(schema)
    return schema


CACHE_WRITE_MULTIPLIER = 1.25  # 5-minute ephemeral cache writes are billed at 1.25x the input rate


def _cost(model: str, usage) -> float:
    """USD for one response. `input_tokens` excludes cached tokens, so cache reads and cache writes are added
    separately; omitting writes under-reports every first call that populates the system-prompt cache."""
    if model not in PRICING:
        log.warning("agent_pricing_unknown_model", model=model)
    inp, out, cache = PRICING.get(model, PRICING["claude-opus-5-5"])
    cached = getattr(usage, "cache_read_input_tokens", 0) or 0
    written = getattr(usage, "cache_creation_input_tokens", 0) or 0
    return round((usage.input_tokens * inp + usage.output_tokens * out + cached * cache
                  + written * inp * CACHE_WRITE_MULTIPLIER) / 1_000_000, 6)


_client: anthropic.Anthropic | None = None


def get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic(api_key=settings.anthropic_api_key, timeout=settings.agent_timeout_seconds, max_retries=3)
    return _client


def ai_mode() -> str:
    if settings.anthropic_api_key:
        return "live"
    return "simulated" if settings.simulated_ai_allowed else "unconfigured"


def _langfuse_log(spec: AgentSpec, run: AgentRun, user_msg: str, output: dict | None) -> None:
    if not (settings.langfuse_public_key and settings.langfuse_secret_key):
        return
    try:
        from langfuse import Langfuse

        lf = Langfuse(public_key=settings.langfuse_public_key, secret_key=settings.langfuse_secret_key,
                      host=settings.langfuse_host, environment=settings.app_env)
        gen = lf.start_observation(
            name=spec.name, as_type="generation", model=run.model, version=spec.prompt_version,
            input=user_msg[:20_000], output=output,
            metadata={"agent_run_id": str(run.id), "workspace_id": str(run.workspace_id), "status": run.status},
            usage_details={"input": run.input_tokens, "output": run.output_tokens},
            cost_details={"total": run.cost_usd},
        )
        gen.end()
        lf.flush()
    except Exception as exc:  # noqa: BLE001 - tracing must never break the product
        log.warning("langfuse_failed", error=str(exc))


def run_agent(
    db: Session | None,
    workspace_id: uuid.UUID | None,
    spec: AgentSpec[OutT],
    payload: Any,
    *,
    subject_type: str | None = None,
    subject_id: uuid.UUID | None = None,
    input_summary: dict | None = None,
) -> AgentResult[OutT]:
    mode = ai_mode()
    run = AgentRun(
        id=uuid.uuid4(), workspace_id=workspace_id, attempts=0, input_tokens=0, output_tokens=0,
        cache_read_tokens=0, cost_usd=0.0, agent=spec.name, prompt_version=spec.prompt_version,
        model="simulator" if mode == "simulated" else settings.anthropic_model,
        status="running", simulated=mode == "simulated", subject_type=subject_type, subject_id=subject_id,
        input_summary=input_summary or {},
    )
    _persist(run)
    started = time.perf_counter()

    if mode == "unconfigured":
        run.status, run.error, run.finished_at = "failed", "ANTHROPIC_API_KEY not configured", datetime.now(UTC)
        _persist(run)
        raise NotConfigured("AI is not configured: set ANTHROPIC_API_KEY.")

    if mode == "simulated":
        output = spec.simulate(payload)
        run.attempts = 1
        _finish(run, started, output.model_dump(mode="json"), "succeeded")
        return AgentResult(output=output, run=run, simulated=True)

    system = spec.system + ("\n\n" + UNTRUSTED_NOTICE if spec.uses_untrusted_content else "")
    user_msg = spec.render(payload)
    messages: list[dict] = [{"role": "user", "content": user_msg}]
    schema = output_schema(spec.output_model)
    last_error = ""
    failure_kind: str | None = None  # provider failures only (not refusals or output validation)
    for attempt in range(1, 3):
        run.attempts = attempt
        try:
            response = get_client().beta.messages.create(
                model=settings.anthropic_model,
                max_tokens=spec.max_tokens,
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=messages,
                output_config={"format": {"type": "json_schema", "schema": schema},
                               "effort": spec.effort or settings.anthropic_effort},
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except anthropic.BadRequestError as exc:
            last_error = f"Bad request: {exc.message}"
            failure_kind = "rejected"
            break
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as exc:
            last_error = f"Anthropic credentials rejected: {exc.message}"
            failure_kind = "auth"
            break
        except anthropic.RateLimitError:
            last_error = "Rate limited by Anthropic after retries"
            failure_kind = "transient"
            break
        except (anthropic.APIConnectionError, anthropic.APITimeoutError):
            last_error = "Could not reach Anthropic (timeout/connection)"
            failure_kind = "transient"
            break
        except anthropic.APIStatusError as exc:
            last_error = f"Anthropic error {exc.status_code}"
            failure_kind = "transient" if exc.status_code >= 500 else "rejected"
            break

        run.request_id = getattr(response, "_request_id", None)
        run.model = getattr(response, "model", run.model)
        run.input_tokens += response.usage.input_tokens
        run.output_tokens += response.usage.output_tokens
        run.cache_read_tokens += getattr(response.usage, "cache_read_input_tokens", 0) or 0
        run.cost_usd = round(run.cost_usd + _cost(run.model, response.usage), 6)  # served model (fallbacks)

        if response.stop_reason == "refusal":
            last_error = "The model declined this request"
            break
        if response.stop_reason == "max_tokens":
            last_error = "Output truncated (max_tokens)"
            break
        text = next((b.text for b in response.content if b.type == "text"), "")
        try:
            output = spec.output_model.model_validate(json.loads(text))
        except (json.JSONDecodeError, ValidationError) as exc:
            last_error = f"Output failed validation: {str(exc)[:500]}"
            # Append the assistant turn verbatim (keeps thinking blocks valid), then ask for a corrected answer.
            messages.append({"role": "assistant", "content": response.content})
            messages.append({"role": "user", "content": f"Your previous answer failed validation:\n{last_error}\n"
                                                        "Return a corrected answer that satisfies every constraint."})
            continue
        _finish(run, started, output.model_dump(mode="json"), "succeeded")
        _langfuse_log(spec, run, user_msg, run.output)
        return AgentResult(output=output, run=run, simulated=False)

    _finish(run, started, None, "failed", last_error)
    if failure_kind:
        from app.services.monitoring import record_provider_failure

        record_provider_failure("anthropic", "messages", failure_kind)
    _langfuse_log(spec, run, user_msg, None)
    log.warning("agent_failed", agent=spec.name, error=last_error, run_id=str(run.id))
    raise AgentError(f"{spec.name} failed: {last_error}", details={"agent_run_id": str(run.id)})


def _finish(run: AgentRun, started: float, output: dict | None, status: str, error: str | None = None) -> None:
    run.output, run.status, run.error = output, status, error
    run.latency_ms = int((time.perf_counter() - started) * 1000)
    run.finished_at = datetime.now(UTC)
    _persist(run)


def _persist(run: AgentRun) -> None:
    """Agent runs are bookkept in their own transaction so failures are recorded even when the caller's
    transaction rolls back. Runs without a workspace (offline evaluation) are not persisted."""
    if run.workspace_id is None:
        return
    with SessionLocal() as s:
        s.merge(run)
        s.commit()
