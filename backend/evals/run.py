"""Agent evaluation runner.

    python -m evals.run                 # all suites; live model if ANTHROPIC_API_KEY is set, else simulators
    python -m evals.run --suite replies --strict   # exit 1 if any threshold is missed

Scores (all computed mechanically, no LLM judge):
- structured_validity: share of outputs that validate against the Pydantic schema (incl. custom validators)
- reply accuracy / unsubscribe recall (pipeline = deterministic guards + reply agent, as in production)
- research faithfulness: verified signals / proposed signals; forbidden-claim violations (facts not in sources);
  expected signal-type recall
- personalization: claims cite only provided signal ids; no template placeholders; no numbers absent from the
  inputs (hallucinated metrics); lint flags; no claimed personalisation when there were no signals
- ICP: industry and title relevance to the profile

Reports are written to evals/reports/<timestamp>.json. Simulator scores are a pipeline smoke test, not a
measure of model quality — the report states which mode ran.
"""

import argparse
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

from app.agents.definitions import (
    ICP_AGENT,
    PERSONALIZATION_AGENT,
    REPLY_AGENT,
    RESEARCH_AGENT,
    ICPInput,
    PersonalizationInput,
    ReplyInput,
    ResearchInput,
    ResearchSource,
)
from app.agents.llm import AgentError, ai_mode, run_agent
from app.services.campaigns import lint_email
from app.services.compliance import detect_unsubscribe
from app.services.research import verify_signals

ROOT = Path(__file__).parent
THRESHOLDS = {
    "replies.accuracy": 0.8, "replies.unsubscribe_recall": 1.0, "replies.structured_validity": 1.0,
    "research.faithfulness": 0.9, "research.forbidden_claim_rate": 0.0, "research.structured_validity": 1.0,
    "personalization.invalid_claim_rate": 0.0, "personalization.hallucinated_number_rate": 0.0,
    "personalization.placeholder_rate": 0.0, "personalization.structured_validity": 1.0,
    "icp.structured_validity": 1.0, "icp.industry_relevance": 0.8,
}


def load(name: str) -> list[dict]:
    return [json.loads(line) for line in (ROOT / "datasets" / f"{name}.jsonl").read_text().splitlines() if line.strip()]


def _call(spec, payload):
    try:
        return run_agent(None, None, spec, payload).output, None
    except AgentError as exc:
        return None, exc.message


def eval_replies() -> dict:
    rows, correct, valid, unsub_total, unsub_hit = [], 0, 0, 0, 0
    for case in load("reply_classification"):
        if detect_unsubscribe(case["reply"]):
            pred, err = "unsubscribe", None
            valid += 1
        else:
            out, err = _call(REPLY_AGENT, ReplyInput(seller_profile={"company_name": "Acme Analytics"}, original_subject="Warehouse errors",
                                                     original_body="Hi — quick note about picking errors.", reply_text=case["reply"],
                                                     contact_name="Pat", sender_name="Al"))
            pred = out.category if out else None
            valid += int(out is not None)
        ok = pred == case["expected"]
        correct += ok
        if case["expected"] == "unsubscribe":
            unsub_total += 1
            unsub_hit += int(pred == "unsubscribe")
        rows.append({"id": case["id"], "expected": case["expected"], "predicted": pred, "ok": ok, "error": err})
    n = len(rows)
    return {"metrics": {"accuracy": correct / n, "unsubscribe_recall": unsub_hit / max(1, unsub_total),
                        "structured_validity": valid / n}, "cases": rows}


def eval_research() -> dict:
    rows, proposed, verified, violations, valid, type_hits, type_total = [], 0, 0, 0, 0, 0, 0
    for case in load("research_faithfulness"):
        sources = [ResearchSource(**s) for s in case["sources"]]
        out, err = _call(RESEARCH_AGENT, ResearchInput(seller_summary="Acme Analytics: warehouse analytics for logistics companies.",
                                                       company_name=case["company"], company_domain=case["domain"],
                                                       company_facts={}, sources=sources))
        if not out:
            rows.append({"id": case["id"], "error": err})
            continue
        valid += 1
        sigs, discarded, _ = verify_signals(out, sources)
        proposed += len(out.signals)
        verified += len(sigs)
        text = f"{out.what_they_do} {out.summary} " + " ".join(s["description"] for s in sigs)
        bad = [t for t in case["must_not_claim"] if t in text.lower()]
        violations += int(bool(bad))
        got = {s["type"] for s in sigs}
        type_total += len(case["expected_signal_types"])
        type_hits += len(set(case["expected_signal_types"]) & got)
        rows.append({"id": case["id"], "signals": len(out.signals), "verified": len(sigs), "discarded": discarded,
                     "forbidden_claims": bad, "types": sorted(got)})
    n = len(load("research_faithfulness"))
    return {"metrics": {"faithfulness": verified / proposed if proposed else 1.0, "forbidden_claim_rate": violations / n,
                        "signal_type_recall": type_hits / type_total if type_total else 1.0, "structured_validity": valid / n},
            "cases": rows}


_NUM = re.compile(r"\b\d[\d,.%]*\b")


def eval_personalization() -> dict:
    rows, emails, invalid_claims, halluc, placeholder, flags_total, valid, fake_personal = [], 0, 0, 0, 0, 0, 0, 0
    cases = load("personalization")
    for case in cases:
        out, err = _call(PERSONALIZATION_AGENT, PersonalizationInput(
            seller_profile=case["seller"], sender_name="Al", contact=case["contact"], company=case["company"],
            signals=case["signals"], steps=case["steps"], style=case["style"]))
        if not out:
            rows.append({"id": case["id"], "error": err})
            continue
        valid += 1
        input_text = json.dumps(case)
        ids = {s["id"] for s in case["signals"]}
        for e in out.emails:
            emails += 1
            bad_ids = [c.signal_id for c in e.personalization if c.signal_id not in ids]
            invalid_claims += int(bool(bad_ids))
            nums = [n for n in _NUM.findall(e.subject + " " + e.body) if n.strip(".,") not in input_text]
            halluc += int(bool(nums))
            placeholder += int(bool(re.search(r"\{\{|\}\}|\[(first ?name|company|name)\]", e.body, re.I)))
            fl = lint_email(e.subject, e.body, e.step_number)
            flags_total += len(fl)
            fake_personal += int(not ids and bool(e.personalization))
            rows.append({"id": f"{case['id']}#{e.step_number}", "subject": e.subject, "words": len(e.body.split()),
                         "invalid_signal_ids": bad_ids, "unsupported_numbers": nums, "lint": fl})
    n = max(1, emails)
    return {"metrics": {"invalid_claim_rate": (invalid_claims + fake_personal) / n, "hallucinated_number_rate": halluc / n,
                        "placeholder_rate": placeholder / n, "lint_flags_per_email": flags_total / n,
                        "structured_validity": valid / len(cases)}, "cases": rows}


def eval_icp() -> dict:
    rows, valid, ind_hits, title_hits, total = [], 0, 0, 0, 0
    for case in load("icp"):
        out, err = _call(ICP_AGENT, ICPInput(profile=case["profile"], count=2))
        if not out:
            rows.append({"id": case["id"], "error": err})
            continue
        valid += 1
        for icp in out.icps:
            total += 1
            inds = " ".join(icp.industries).lower()
            titles = " ".join(icp.job_titles).lower()
            ind_ok = any(t in inds for t in case["expect_industry_terms"])
            title_ok = any(t in titles for t in case["expect_title_terms"])
            ind_hits += ind_ok
            title_hits += title_ok
            rows.append({"id": case["id"], "name": icp.name, "industry_ok": ind_ok, "title_ok": title_ok,
                         "sizes": icp.company_sizes, "countries": icp.countries})
    n = len(load("icp"))
    return {"metrics": {"structured_validity": valid / n, "industry_relevance": ind_hits / max(1, total),
                        "title_relevance": title_hits / max(1, total)}, "cases": rows}


SUITES = {"replies": eval_replies, "research": eval_research, "personalization": eval_personalization, "icp": eval_icp}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", choices=list(SUITES), action="append")
    ap.add_argument("--strict", action="store_true", help="exit 1 if any threshold is missed")
    args = ap.parse_args(argv)
    mode = ai_mode()
    report = {"run_at": datetime.now(UTC).isoformat(), "mode": mode, "suites": {}, "failures": []}
    for name in args.suite or list(SUITES):
        res = SUITES[name]()
        report["suites"][name] = res
        for metric, value in res["metrics"].items():
            key = f"{name}.{metric}"
            if key in THRESHOLDS:
                limit = THRESHOLDS[key]
                ok = value <= limit if metric.endswith("_rate") else value >= limit
                if not ok:
                    report["failures"].append({"metric": key, "value": round(value, 3), "threshold": limit})
        print(f"[{mode}] {name}: " + ", ".join(f"{k}={v:.2f}" for k, v in res["metrics"].items()))
    out_dir = ROOT / "reports"
    out_dir.mkdir(exist_ok=True)
    path = out_dir / f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%S')}_{mode}.json"
    path.write_text(json.dumps(report, indent=2, default=str))
    print(f"report: {path}")
    if report["failures"]:
        print("below threshold: " + "; ".join(f"{f['metric']}={f['value']} (needs {f['threshold']})" for f in report["failures"]))
    if mode == "simulated":
        print("NOTE: simulated mode measures pipeline plumbing only. Set ANTHROPIC_API_KEY to evaluate the model.")
    return 1 if args.strict and report["failures"] else 0


if __name__ == "__main__":
    sys.exit(main())
