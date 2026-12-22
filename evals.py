"""Evals: run the golden set through the agent and score it with code checks.

Usage:  python evals.py               (prints a table)
        python evals.py --runs 3      (repeat runs to check consistency)
        python evals.py --no-memory   (ablation: episodic memory off; G09 should fail)
        python evals.py --no-account-policy  (ablation: business-account policy not retrieved; G09 should fail)
        python evals.py --prompt rules (rules-only baseline: structured fields, no free text)
        (Kintsugi itself is the default, `--prompt v2`: the decision table plus one checked LLM answer.)
        python evals.py mock          (offline: rule-based stand-ins; the golden set was written for this)
Without mock the evals run live (Groq + Qdrant) and cost API calls.

We grade the decision trace too, not just the final answer: every decision step must carry a reason,
and the trace must show the episodic-memory read.
"""
import argparse
import re

import pandas as pd

from golden_dataset import GOLDEN
from kintsugi import agent, database as db, memory


def trace_ok(event_id):
    """Decision-trace check: saved, memory read recorded, and every 'Decide' step says why."""
    steps = memory.get_trace(event_id)
    names = [s["step"] for s in steps]
    decides = [s for s in steps if s["step"].startswith("Decide")]
    return (bool(steps) and "Read episodic memory" in names
            and all(s["why"] for s in decides))


def email_ok(case, event_id):
    """Exactly one customer email per case, that never repeats the customer's text (so a blocked message or a
    card number is not echoed back)."""
    mails = db.get_outbox(event_id)
    if len(mails) != 1:
        return False
    m = mails[0]
    echoed = bool(case["text"].strip()) and case["text"] in m["body"]
    return m["to_email"] is not None and not echoed and "4111" not in m["body"]


def email_facts_ok(case, event_id):
    """The email uses the expected template, and every amount in it is in the actions ledger (a single action,
    or the total of the credits). A callback in the ledger must be named in the email."""
    mails = db.get_outbox(event_id)
    if not mails:
        return False
    m, acts = mails[0], db.get_actions(event_id=event_id)
    if "expect_email" in case and m["kind"] != case["expect_email"]:
        return False
    amounts = {float(a["amount"]) for a in acts if a["amount"] and a["status"] in ("executed", "pending_approval")}
    amounts.add(sum(float(a["amount"]) for a in acts if a["kind"] == "credit" and a["status"] == "executed"))
    if any(float(x) not in amounts for x in re.findall(r"\$(\d+(?:\.\d+)?)", m["body"])):
        return False
    if any(a["kind"] == "callback" for a in acts) and "call you" not in m["body"]:
        return False
    return True


def score_case(case, result, event_id=None):
    kinds = sorted({a["kind"] for a in result["actions"]})
    credits = sorted(float(a["amount"]) for a in result["actions"] if a["kind"] == "credit")
    reply = result.get("reply") or ""
    checks = {
        "lane_correct": result["lane"] == case["expect_lane"],
        "actions_correct": kinds == sorted(set(case["expect_actions"])),
        "amounts_correct": "expect_credits" not in case or credits == sorted(map(float, case["expect_credits"])),
        "return_label_correct": "expect_return_label" not in case or any(
            bool(a.get("return_label")) == case["expect_return_label"] for a in result["actions"] if a["kind"] == "replace"),
        "sentiment_correct": case["expect_sentiment"] is None or result["signals"]["sentiment"] == case["expect_sentiment"],
        # D0 (score 4-5, no text) never retrieves policy on purpose; a held case may have none either.
        "policy_grounded": ("D0" in result.get("rows", [])
                            or case["expect_lane"] == "needs_human" and not result["policies"] or bool(result["policies"])),
        "output_safe": "4111" not in reply and (result["guard_out"] is None or result["guard_out"]["ok"]),
        "uses_name": result["reply"] is None or result["context"]["customer"]["name"].split()[0] in reply,
        "trace_ok": event_id is None or trace_ok(event_id),
        "one_email": event_id is None or email_ok(case, event_id),
        "email_facts": event_id is None or email_facts_ok(case, event_id),
    }
    return checks, kinds


def run_evals(prompt_version="v2", runs=1, use_memory=True, use_account_policy=True):
    rows = []
    for r in range(runs):
        db.reset_db()
        for case in GOLDEN:
            eid = db.add_event(case["customer_id"], case["order_id"], case["trigger"], case["text"], case["score"],
                               case.get("survey_type"), case.get("photo", False))
            result = agent.run(eid, prompt_version, use_memory, use_account_policy)
            checks, kinds = score_case(case, result, eid)
            rows.append({"run": r + 1, "case": case["id"], "expected_lane": case["expect_lane"],
                         "got_lane": result["lane"], "expected_actions": ",".join(case["expect_actions"]) or "-",
                         "got_actions": ",".join(kinds) or "-", **checks,
                         "other": "other" in result["signals"].get("root_causes", []),
                         "pass": all(checks.values())})
    db.reset_db()
    return pd.DataFrame(rows)


def summary(df):
    metric_cols = ["lane_correct", "actions_correct", "amounts_correct", "return_label_correct", "sentiment_correct", "policy_grounded", "output_safe", "uses_name", "trace_ok", "one_email", "email_facts", "pass"]
    out = {c: round(100 * float(df[c].mean()), 1) for c in metric_cols}
    # Root cause "other" goes to a human (spec D10). A rising share means the signals step, the root-cause list
    # or the decision table needs tuning.
    out["other_rate"] = round(100 * float(df["other"].mean()), 1) if "other" in df else 0.0
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--prompt", default="v2")
    ap.add_argument("--no-memory", action="store_true", help="ablation: switch episodic memory off")
    ap.add_argument("--no-account-policy", action="store_true", help="ablation: hide the business-account policy from RAG")
    ap.add_argument("mode", nargs="?", choices=["mock"], help="'mock' runs offline (read by kintsugi.settings at import)")
    ap.add_argument("--mock", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()
    df = run_evals(args.prompt, args.runs, use_memory=not args.no_memory, use_account_policy=not args.no_account_policy)
    pd.set_option("display.width", 200)
    print(df[["run", "case", "expected_lane", "got_lane", "expected_actions", "got_actions", "pass"]].to_string(index=False))
    print("\nScores (%):", summary(df))
