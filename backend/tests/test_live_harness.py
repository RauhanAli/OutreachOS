"""The live-check harness itself (app/live). Runs the domain commands against the dev sink so the harness logic is
tested in CI; this is NOT evidence that any provider works (that is what `python -m app.live` produces)."""

import pytest

from app.core.config import settings
from app.live import Check, Manual, Skip, redact, run
from app.live import domains as live_domains


@pytest.fixture
def dev_sink(monkeypatch):
    monkeypatch.setattr(settings, "email_transport", "dev_sink")
    monkeypatch.setitem(live_domains.SAFE_DOMAINS, "dev_sink", ("example.test",))


def _one(results, check):
    return next(r for r in results if r.check == check)


def test_domain_cycle_cross_tenant_suspend_subdomain_remove(db, dev_sink):
    cmd = live_domains.cmd
    assert _one(cmd("register", "dev_sink", "lc.acme-live.io", None), "domain_register").status == "passed"
    assert _one(cmd("status", "dev_sink", "lc.acme-live.io", None), "domain_verify").status == "passed"
    sent = _one(cmd("send", "dev_sink", "lc.acme-live.io", "inbox@example.test"), "send")
    assert sent.status == "passed" and sent.evidence["provider_message_id"].startswith("devsink-")

    cross = cmd("cross-tenant", "dev_sink", "lc.acme-live.io", None)
    assert [r.status for r in cross] == ["passed", "passed"], [r.detail for r in cross]
    assert "transport calls=0" in cross[0].detail

    assert _one(cmd("suspend", "dev_sink", "lc.acme-live.io", None), "domain_suspend").status == "passed"
    assert _one(cmd("subdomain", "dev_sink", "lc.acme-live.io", None), "subdomain_ownership").status == "passed"
    assert _one(cmd("remove", "dev_sink", "lc.acme-live.io", None), "domain_remove").status == "failed"  # dev sink
    # (the dev sink keeps no identities, so "deleted at the provider" can't be observed: reported as failed, never
    # as a false pass)


def test_send_refuses_unapproved_recipients(db, dev_sink):
    live_domains.cmd("register", "dev_sink", "lc2.acme-live.io", None)
    with pytest.raises(SystemExit, match="test address"):
        live_domains.cmd("send", "dev_sink", "lc2.acme-live.io", "ceo@realcompany.com")


def test_cross_tenant_fails_if_guard_is_bypassed(db, dev_sink, monkeypatch):
    """If authorize_sender stopped blocking, the harness must report failure (it must be able to fail)."""
    from app.services import campaigns as campaign_svc

    live_domains.cmd("register", "dev_sink", "lc3.acme-live.io", None)
    monkeypatch.setattr(campaign_svc, "authorize_sender", lambda *a, **k: None)
    results = live_domains.cmd("cross-tenant", "dev_sink", "lc3.acme-live.io", None)
    assert _one(results, "cross_tenant_dispatch").status == "failed"


def test_runner_statuses_and_redaction(monkeypatch):
    import app.live as live

    def ok():
        return {"detail": "fine", "api_key": "sk_test_abc", "note": "token sk-ant-api03-zzz", "input_tokens": 5}

    def skip():
        raise Skip("no creds")

    def manual():
        raise Manual("needs a browser")

    def boom():
        raise RuntimeError("leaked re_123456789 in error")

    monkeypatch.setattr(live, "REGISTRY", [Check("p", "ok", ok), Check("p", "skip", skip), Check("p", "manual", manual),
                                           Check("p", "boom", boom), Check("p", "paid", ok, spends=True)])
    res = {r.check: r for r in run(None, spend=False)}
    assert res["ok"].status == "passed" and res["ok"].evidence["api_key"] == "[redacted]"
    assert res["ok"].evidence["note"] == "token sk-ant-[redacted]" and res["ok"].evidence["input_tokens"] == 5
    assert res["skip"].status == "not_run" and res["manual"].status == "manual"
    assert res["boom"].status == "failed" and "re_123456789" not in res["boom"].detail
    assert res["paid"].status == "not_run" and "--spend" in res["paid"].detail
    assert redact({"Authorization": "Bearer x"}) == {"Authorization": "[redacted]"}
