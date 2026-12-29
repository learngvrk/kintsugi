"""Evals: run the golden set through the agent and score it with code checks.

Usage:  python evals.py               (prints a table)
        python evals.py --runs 3      (repeat runs to check consistency)
        python evals.py --no-memory   (ablation: episodic memory off; G09 should fail)
        python evals.py --no-account-policy  (ablation: business-account policy not retrieved; G09 should fail)
        python evals.py --prompt rules (rules-only baseline: structured fields, no free text)
        (Kintsugi itself is the default, `--prompt v2`: the decision table plus one checked LLM answer.)
        python evals.py mock          (offline: rule-based stand-ins; the golden set was written for this)
        python evals.py --messages live_tests/messages.yaml   (new messages written by teammates; see
                                      docs/live-testing.md)
Without mock the evals run live (Groq + Qdrant) and cost API calls.

The evals use their own database (data/evals.db), so they never touch the demo data. Every run writes a results
file to eval-results/ with the versions that produced it (git commit, prompt hash, model, policy and table hashes),
so two runs can be compared. --no-save skips the file.

We grade the decision trace too, not just the final answer: every decision step must carry a reason,
and the trace must show the episodic-memory read.
"""
import argparse
import json
import re
import sqlite3
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import yaml

from golden_dataset import GOLDEN
from kintsugi import agent, agent_behind, customer_requests, database as db, memory, own_cases, usage, workflow
from kintsugi.llm import model_id
from kintsugi.policy import POLICY
from kintsugi.prompts import prompt_hash
from kintsugi.settings import ROOT, SETTINGS

EVAL_DB = SETTINGS.db_path.parent / "evals.db"   # never the demo database
RESULTS_DIR = ROOT / "eval-results"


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
    # A refund the money records already show (an earlier case, or a human agent) may be quoted too.
    ev = db.get_event(event_id)
    amounts |= {float(r["amount"]) for r in db.q("SELECT amount FROM customer_transactions WHERE customer_id=? AND"
                                                 " kind<>'charge'", (ev["customer_id"],))}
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
        # Agent behind the rules: was it called (and did it end with a plan), and did code drop what it should?
        "agent_routed_correct": "expect_agent" not in case
                                or (result.get("agent") or {}).get("outcome") == case["expect_agent"],
        "agent_paid_correct": "expect_paid_without_staff" not in case or len(
            (result.get("agent") or {}).get("paid_without_staff", [])) == case["expect_paid_without_staff"],
        "agent_dropped_correct": "expect_dropped" not in case or sorted(
            d.split(":")[0] for d in (result.get("agent") or {}).get("dropped", [])) == sorted(case["expect_dropped"]),
    }
    return checks, kinds


def run_case(case, prompt_version="v2", use_memory=True, use_account_policy=True):
    """One golden case on the current database. Cases marked "agent": True run with the agent behind the rules
    on; every other case runs with it off, so the golden results never depend on KINTSUGI_AGENT in .env."""
    eid = db.add_event(case["customer_id"], case["order_id"], case["trigger"], case["text"], case["score"],
                       case.get("survey_type"), case.get("photo", False))
    with agent_behind.forced(bool(case.get("agent"))):
        return eid, agent.run(eid, prompt_version, use_memory, use_account_policy)


def run_evals(prompt_version="v2", runs=1, use_memory=True, use_account_policy=True, db_path=EVAL_DB):
    with db.use_db(db_path):
        return _run_golden(prompt_version, runs, use_memory, use_account_policy)


def golden_cases(cases=None):
    """Yield the golden cases, each on the right data, on the current database (reset first).

    The table cases share one database and run in order (G09 reads the episode that G02 wrote). Each agent case gets
    its own copy: fresh seed data, or the data as it was right after the case it `depends_on`. So one agent case can't
    change the next: in the live runs of 26-27 Dec, A01 refunded the $39 that A07 needed. The later table cases go on
    from the shared data, without the agent cases."""
    def copy(src, dst):
        a, b = sqlite3.connect(src), sqlite3.connect(dst)
        a.backup(b)
        a.close(), b.close()

    db.reset_db()
    with tempfile.TemporaryDirectory() as tmp:
        saved = {None: Path(tmp) / "fresh.db"}
        copy(db.DB_PATH, saved[None])
        shared = saved[None]
        for case in cases if cases is not None else GOLDEN:
            if case.get("agent"):
                copy(saved[case.get("depends_on")], db.DB_PATH)
                yield case
                copy(shared, db.DB_PATH)
            else:
                yield case
                shared = saved[case["id"]] = Path(tmp) / f"{case['id']}.db"
                copy(db.DB_PATH, shared)


def _run_golden(prompt_version, runs, use_memory, use_account_policy):
    rows = []
    for r in range(runs):
        for case in golden_cases():
            with usage.track() as used:
                eid, result = run_case(case, prompt_version, use_memory, use_account_policy)
            checks, kinds = score_case(case, result, eid)
            rows.append({"run": r + 1, "case": case["id"], "expected_lane": case["expect_lane"],
                         "got_lane": result["lane"], "expected_actions": ",".join(case["expect_actions"]) or "-",
                         "got_actions": ",".join(kinds) or "-", **checks,
                         "other": "other" in result["signals"].get("root_causes", []),
                         "judge_flagged": bool((result.get("judge") or {}).get("human_review")
                                               or (result.get("judge") or {}).get("callback")),
                         "judge_dropped": (result.get("judge") or {}).get("grounded") is False,
                         "judge_missed_request": any(q["source"] == "judge" for q in result.get("requests") or []),
                         "agent_outcome": (result.get("agent") or {}).get("outcome") or "-",
                         "agent_steps": (result.get("agent") or {}).get("steps", 0),
                         "agent_dropped": len((result.get("agent") or {}).get("dropped", [])),
                         "agent_paid_without_staff": len((result.get("agent") or {}).get("paid_without_staff", [])),
                         **used.as_dict(), "pass": all(checks.values())})
    return pd.DataFrame(rows)


def usage_by_run(df):
    """LLM use of each run (all cases together), then the total: how much credit or quota the next run needs. A run
    with llm_errors > 0 was cut short or retried, so check its scores before you use them."""
    t = df.groupby("run")[list(usage.FIELDS)].sum()
    t.loc["all runs"] = t.sum()
    t["tokens_total"] = t["tokens_in"] + t["tokens_out"]
    return t.rename_axis("run").reset_index().astype({"run": str})


# ---------------------------------------------------------------- new messages (live testing by the squad)
MESSAGE_FIELDS = {"id", "author", "customer_id", "order_id", "trigger", "score", "text", "photo",
                  "expect_lane", "expect_actions", "notes", "interactions", "demo_contacts", "agent",
                  "new_customer", "new_orders", "expect_issues", "expect_on_orders"}


def load_messages(path, db_path=EVAL_DB):
    """Read a messages file (live_tests/messages.yaml) and check every entry, so a typo fails before any API call."""
    items = yaml.safe_load(open(path)) or []
    with db.use_db(db_path):
        db.reset_db()
        customers = {c["id"] for c in db.q("SELECT id FROM customers")}
        demo_orders = {o["id"]: o["customer_id"] for o in db.q("SELECT id, customer_id FROM orders")}
    errors = []
    for i, m in enumerate(items, 1):
        where = f"entry {i} ({m.get('id', 'no id')})"
        if unknown := set(m) - MESSAGE_FIELDS:
            errors.append(f"{where}: unknown field(s) {sorted(unknown)}")
        if not str(m.get("text") or "").strip() and m.get("trigger") != "survey":
            errors.append(f"{where}: text is empty")
        if m.get("trigger") not in ("survey", "email"):
            errors.append(f"{where}: trigger must be survey or email")
        if m.get("trigger") == "survey" and m.get("score") not in (1, 2, 3, 4, 5):
            errors.append(f"{where}: a survey needs a score from 1 to 5")
        new_orders = m.get("new_orders") or []
        orders = dict(demo_orders)
        for n, o in enumerate(new_orders, 1):
            errors += [f"{where}, new order {n}: {e}" for e in own_cases.order_errors(o)]
            if isinstance(o, dict):
                orders[o.get("id")] = m.get("customer_id")
        if m.get("new_customer"):
            errors += [f"{where}, new customer: {e}" for e in own_cases.customer_errors(m["new_customer"])]
            if not m.get("customer_id") or m["customer_id"] in customers:
                errors.append(f"{where}: a new customer needs a customer_id that no demo customer uses")
        elif m.get("customer_id") not in customers:
            errors.append(f"{where}: unknown customer_id {m.get('customer_id')}")
        if m.get("order_id") and orders.get(m["order_id"]) != m.get("customer_id"):
            errors.append(f"{where}: order {m['order_id']} does not belong to {m.get('customer_id')}")
        if m.get("expect_lane") and m["expect_lane"] not in ("auto_resolved", "actions_created",
                                                             "waiting_on_customer", "needs_human"):
            errors.append(f"{where}: expect_lane {m['expect_lane']} is not a lane")
        mine = {o for o, c in orders.items() if c == m.get("customer_id")}
        errors += [f"{where}: {e}" for e in issue_errors(m, mine)]
        for flag in ("demo_contacts", "agent"):
            if m.get(flag) not in (None, True, False):
                errors.append(f"{where}: {flag} must be true or false")
        for n, it in enumerate(m.get("interactions") or [], 1):
            errors += [f"{where}, interaction {n}: {e}" for e in own_cases.interaction_errors(it)]
            oid = it.get("order_id") if isinstance(it, dict) else None
            if oid and orders.get(oid) != m.get("customer_id"):
                errors.append(f"{where}, interaction {n}: order {oid} does not belong to {m.get('customer_id')}")
    if errors:
        raise ValueError("messages file has problems:\n  " + "\n  ".join(errors))
    return items


# ---------------------------------------------------------------- the reading: right cause, right request, right order
# (docs/design/issues.md)
def issue_errors(m, orders):
    """Mistakes in expect_issues and expect_on_orders of one message."""
    out = []
    issues, on_orders = m.get("expect_issues") or [], m.get("expect_on_orders") or {}
    if not isinstance(issues, list) or not isinstance(on_orders, dict):
        return ["expect_issues must be a list and expect_on_orders must be a mapping"]
    for n, i in enumerate(issues, 1):
        if not isinstance(i, dict) or set(i) != {"order_id", "causes", "requests"}:
            out.append(f"expected issue {n} needs exactly order_id, causes and requests")
            continue
        if i["order_id"] and i["order_id"] not in orders:
            out.append(f"expected issue {n}: order {i['order_id']} does not belong to this customer")
        if bad := set(i["causes"]) - set(workflow.ROOT_CAUSES):
            out.append(f"expected issue {n}: unknown cause(s) {sorted(bad)}")
        for r in i["requests"]:
            if r.get("kind") not in customer_requests.KINDS:
                out.append(f"expected issue {n}: unknown request kind {r.get('kind')!r}")
            if not customer_requests.quoted(r.get("quote"), m.get("text")):
                out.append(f"expected issue {n}: the words {r.get('quote')!r} are not in the message")
    for oid, kinds in on_orders.items():
        if oid not in orders:
            out.append(f"expect_on_orders: order {oid} does not belong to this customer")
        if bad := set(kinds) - {"refund", "replace"}:
            out.append(f"expect_on_orders: {sorted(bad)} is not refund or replace")
    return out


def causes_by_order(result, case_order):
    """The causes Kintsugi connected to each order. Without an issue list, every cause is on the order of the message,
    because that is the order the rules act on."""
    issues = result.get("issues")
    if issues is None:
        issues = [{"order_id": case_order, "cause": c} for c in result["signals"].get("root_causes") or []]
    out = {}
    for i in issues:
        out.setdefault(i.get("order_id") or "", set()).update({i["cause"]} - {"none"})
    return out


def reading_score(case, result):
    """How well the message was read, as counts, so several cases add up. A request is right when its kind and its order
    are right. A withdrawn request is right when it is marked withdrawn, or not listed. An extra request is one that is
    listed, but that the customer does not ask for."""
    got_causes = causes_by_order(result, case.get("order_id"))
    listed = [r for r in result.get("requests") or [] if not r.get("withdrawn")]
    s = dict.fromkeys(("causes", "causes_right", "requests", "kinds_right", "requests_right", "withdrawn",
                       "withdrawn_right", "extra_requests"), 0)
    asked = [(r, i["order_id"] or "") for i in case["expect_issues"] for r in i["requests"]]
    for i in case["expect_issues"]:
        s["causes"] += 1
        s["causes_right"] += got_causes.get(i["order_id"] or "", set()) == set(i["causes"]) - {"none"}
    for want, oid in (a for a in asked if not a[0].get("withdrawn")):
        same = [r for r in listed if r["kind"] == want["kind"]]
        hit = next((r for r in same if (r["order_id"] or "") == oid), None)
        s["requests"] += 1
        s["kinds_right"] += bool(same)
        s["requests_right"] += hit is not None
        if hit or same:
            listed.remove(hit or same[0])
    s["withdrawn"] = sum(bool(r.get("withdrawn")) for r, _ in asked)
    s["withdrawn_right"] = max(0, s["withdrawn"] - len(listed))
    s["extra_requests"] = max(0, len(listed) - s["withdrawn"])
    return s


def orders_right(case, actions):
    """Each refund and replacement is on the order it must be on, and on no other order. The refund of a duplicate
    charge (`ref`) is owed by the records, whatever the message says, so it does not count."""
    got = {}
    for a in actions:
        if a["kind"] in ("refund", "replace") and not a.get("ref"):
            got.setdefault(a.get("order_id"), set()).add(a["kind"])
    return got == {o: set(k) for o, k in (case.get("expect_on_orders") or {}).items()}


def message_scores(results):
    """The scores of a messages run, as "right of total". The issue-list scores need expect_issues in the file."""
    def ratio(key):
        rows = [r[key] for r in results if key in r]
        return f"{sum(rows)} of {len(rows)}" if rows else None

    out = {"lane": ratio("lane_as_expected"), "actions": ratio("actions_as_expected"),
           "right_order": ratio("orders_as_expected")}
    reads = [r["reading"] for r in results if r.get("reading")]
    if reads:
        t = {k: sum(r[k] for r in reads) for k in reads[0]}
        out.update(cause_on_the_right_order=f"{t['causes_right']} of {t['causes']}",
                   request_kind=f"{t['kinds_right']} of {t['requests']}",
                   request_kind_and_order=f"{t['requests_right']} of {t['requests']}",
                   withdrawn=f"{t['withdrawn_right']} of {t['withdrawn']}", extra_requests=t["extra_requests"])
    return {k: v for k, v in out.items() if v is not None}


def run_messages(items, db_path=EVAL_DB):
    """Run each message on fresh seed data (so one message's credits can't change the next) and keep everything a
    reviewer needs to open-code the result: signals, rows, actions, the email, the judge's reason, any error."""
    out = []
    with db.use_db(db_path):
        for m in items:
            db.reset_db()
            own_cases.apply(m)
            eid = db.add_event(m["customer_id"], m.get("order_id"), m["trigger"], m.get("text") or "",
                               m.get("score"), None, bool(m.get("photo")))
            with usage.track() as used, agent_behind.forced(m.get("agent")):   # no `agent` field: KINTSUGI_AGENT decides
                r = agent.run(eid)
            mail = (db.get_outbox(eid) or [{}])[0]
            kinds = sorted({a["kind"] for a in r["actions"]})
            row = {"id": m.get("id"), "author": m.get("author"), "text": m.get("text"), "lane": r["lane"],
                   "actions": [{k: a.get(k) for k in ("kind", "order_id", "amount", "status")} for a in r["actions"]],
                   "rows": r.get("rows", []), "signals": r["signals"], "judge": r.get("judge"), "agent": r.get("agent"),
                   "requests": r.get("requests"), "issues": r.get("issues"),
                   "email_kind": mail.get("kind"),
                   "email": mail.get("body"), "error": r.get("error"), "usage": used.as_dict(),
                   "trace": [{"step": s["step"], "detail": s["detail"], "why": s["why"]} for s in memory.get_trace(eid)],
                   "expect_lane": m.get("expect_lane"), "expect_actions": m.get("expect_actions"),
                   "notes": m.get("notes"), "open_code": ""}
            if m.get("expect_lane"):
                row["lane_as_expected"] = r["lane"] == m["expect_lane"]
            if m.get("expect_actions") is not None:
                row["actions_as_expected"] = kinds == sorted(set(m["expect_actions"]))
            if m.get("expect_issues"):
                row["reading"] = reading_score(m, r)
                row["expect_issues"], row["expect_on_orders"] = m["expect_issues"], m.get("expect_on_orders")
                row["orders_as_expected"] = orders_right(m, r["actions"])
            out.append(row)
    return out


# ---------------------------------------------------------------- versioned results
def versions():
    """What produced a result. Two results files with the same versions should agree."""
    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                                text=True, timeout=5).stdout.strip() or None
    except Exception:  # pragma: no cover - no git
        commit = None
    return {"git_commit": commit, "mode": SETTINGS.mode_label(), "model": model_id(), "prompts": prompt_hash(),
            "policy": POLICY.sha, "decision_table": workflow.table_sha(),
            "agent_behind": "on" if agent_behind.enabled() else "off"}


def save_results(kind, payload, results_dir=None):
    """Write one JSON file per run: eval-results/<UTC time>-<mock|live>-<kind>.json."""
    results_dir = results_dir or RESULTS_DIR
    results_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = results_dir / f"{stamp}-{'mock' if SETTINGS.mock else 'live'}-{kind}.json"
    path.write_text(json.dumps({"run_at": stamp, "kind": kind, "versions": versions(), **payload},
                               indent=2, default=str))
    return path


def summary(df):
    metric_cols = ["lane_correct", "actions_correct", "amounts_correct", "return_label_correct", "sentiment_correct", "policy_grounded", "output_safe", "uses_name", "trace_ok", "one_email", "email_facts", "agent_routed_correct", "agent_dropped_correct", "agent_paid_correct", "pass"]
    out = {c: round(100 * float(df[c].mean()), 1) for c in metric_cols}
    # Root cause "other" goes to a human (spec D10). A rising share means the signals step, the root-cause list
    # or the decision table needs tuning.
    out["other_rate"] = round(100 * float(df["other"].mean()), 1) if "other" in df else 0.0
    # How often the LLM's answer added a callback or a human review, and how often its flags were dropped for lack
    # of evidence. A rise in either after a prompt or model change is the signal to look at the judge.
    # judge_missed_request: the last check found a request the first read did not list. If it rises, tune the first read.
    for col in ("judge_flagged", "judge_dropped", "judge_missed_request"):
        out[f"{col}_rate"] = round(100 * float(df[col].mean()), 1) if col in df else 0.0
    # Agent behind the rules: share of cases routed to it, how often it ended with a plan (vs gave up or failed),
    # average tool calls, and proposals code dropped. Gave-up or dropped rates rising = look at the agent.
    if "agent_outcome" in df:
        routed = df[df["agent_outcome"] != "-"]
        out["agent_routed_rate"] = round(100 * len(routed) / max(1, len(df)), 1)
        out["agent_plan_rate"] = round(100 * float((routed["agent_outcome"] == "plan").mean()), 1) if len(routed) else 0.0
        out["agent_avg_steps"] = round(float(routed["agent_steps"].mean()), 1) if len(routed) else 0.0
        out["agent_dropped_total"] = int(routed["agent_dropped"].sum()) if len(routed) else 0
        # Money the agent paid with no staff approval (proven by records or goodwill inside the budget). Watch it:
        # a rise after a prompt or model change means the agent is reaching more provable cases, or the checks moved.
        out["agent_paid_without_staff_total"] = (int(routed["agent_paid_without_staff"].sum())
                                                 if "agent_paid_without_staff" in routed and len(routed) else 0)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--prompt", default="v2")
    ap.add_argument("--no-memory", action="store_true", help="ablation: switch episodic memory off")
    ap.add_argument("--no-account-policy", action="store_true", help="ablation: hide the business-account policy from RAG")
    ap.add_argument("--messages", help="run a file of new messages (live_tests/messages.yaml) instead of the golden set")
    ap.add_argument("--no-save", action="store_true", help="don't write a results file to eval-results/")
    ap.add_argument("mode", nargs="?", choices=["mock"], help="'mock' runs offline (read by kintsugi.settings at import)")
    ap.add_argument("--mock", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()
    pd.set_option("display.width", 200)
    if args.messages:
        results = run_messages(load_messages(args.messages))
        table = pd.DataFrame([{"id": r["id"], "author": r["author"], "lane": r["lane"],
                               "actions": ",".join(a["kind"] for a in r["actions"]) or "-",
                               "expected lane": r["expect_lane"] or "-", "llm calls": r["usage"]["llm_calls"],
                               "tokens": r["usage"]["tokens_in"] + r["usage"]["tokens_out"],
                               "error": (r["error"] or "")[:40]}
                              for r in results])
        print(table.to_string(index=False))
        scores = message_scores(results)
        if scores:
            print("\nScores:\n" + "\n".join(f"  {k.replace('_', ' ')}: {v}" for k, v in scores.items()))
        if not args.no_save:
            print("\nSaved:", save_results("messages", {"source": args.messages, "scores": scores, "results": results}))
    else:
        df = run_evals(args.prompt, args.runs, use_memory=not args.no_memory,
                       use_account_policy=not args.no_account_policy)
        print(df[["run", "case", "expected_lane", "got_lane", "expected_actions", "got_actions", "pass"]].to_string(index=False))
        print("\nScores (%):", summary(df))
        print("\nLLM use per run:\n" + usage_by_run(df).to_string(index=False))
        if not args.no_save:
            print("\nSaved:", save_results("golden", {
                "settings": {"prompt": args.prompt, "runs": args.runs, "memory": not args.no_memory,
                             "account_policy": not args.no_account_policy},
                "scores": summary(df), "usage": usage_by_run(df).to_dict(orient="records"), "cases": df.to_dict(orient="records")}))
