"""Use case -> tool map: runs every golden case offline and records, in order, every tool and code step it hits.

    python scripts/gen_tool_map.py        writes docs/tool-map.md and docs/tool-map.json

The map is generated from a real run (mock mode, fixed clock, fresh database), not written by hand, so it can't
drift from the code. Each step is tagged with its stage and with who calls it (code, LLM in live mode, or a tool
calling another tool). Re-run it after any change to the workflow, the tools or the golden set.
"""
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

os.environ["KINTSUGI_MODE"] = "mock"
os.environ["LANGSMITH_TRACING"] = "false"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["KINTSUGI_DB"] = str(Path(tempfile.mkdtemp()) / "tool-map.db")

from golden_dataset import GOLDEN  # noqa: E402
from kintsugi import agent, agent_behind, clock, database as db, emails, memory, retrieval, signals, tools  # noqa: E402

RT = agent_behind.ReadTools

clock.now = lambda: datetime(2026, 12, 19, 10, 0, 0)

# (module, attribute, stage, label). The tools catalogue: action tools, gates inside them, and the code steps around.
HOOKS = [
    (agent, "check_input", "2 Input guardrail", "check_input"),
    (tools, "get_order_details", "3 Context", "get_order_details"),
    (memory, "recent_episodes", "3 Context", "recent_episodes"),
    (signals, "extract", "4 Signals", "signals.extract"),
    (retrieval, "search_policy", "5 Policy", "search_policy"),
    (tools, "apply_credit", "6 Act", "apply_credit"),
    (tools, "issue_refund", "6 Act", "issue_refund"),
    (tools, "send_replacement", "6 Act", "send_replacement"),
    (tools, "create_case", "6 Act", "create_case"),
    (tools, "escalate", "6 Act", "escalate"),
    (tools, "schedule_callback", "6 Act", "schedule_callback"),
    (tools, "record_promise", "6 Act", "record_promise"),
    (tools, "limit_gate", "gate", "limit_gate"),
    (db, "insert_goodwill_credit", "gate", "goodwill_cap"),
    (emails, "check_personal", "8 Output guardrail", "check_personal"),
    (tools, "fulfilment_tickets", "9 Close", "fulfilment_tickets"),
    (tools, "open_ticket", "9 Close", "open_ticket"),
    (emails, "build", "9 Close", "emails.build"),
    (db, "queue_email", "9 Close", "queue_email"),
    (memory, "write_episode", "9 Close", "write_episode"),
    # Agent behind the rules (cases marked "agent": True). The router hands D10 / D10-ask to `investigate`, which
    # calls the agent's read tools, then `check_plan`, then the same guarded action tools as the table.
    (agent_behind, "investigate", "6 Act", "agent.investigate"),
    (RT, "list_orders", "7 Agent", "read.list_orders"),
    (RT, "order_details", "7 Agent", "read.order_details"),
    (RT, "past_contacts", "7 Agent", "read.past_contacts"),
    (RT, "search_policy", "7 Agent", "read.search_policy"),
    (RT, "account_history", "7 Agent", "read.account_history"),
    (agent_behind, "check_plan", "7 Agent", "agent.check_plan"),
]
LOG = []


def _outcome(label, args, kwargs, out):
    if label in ("apply_credit", "issue_refund", "send_replacement") and isinstance(out, dict):
        amt = out.get("amount")
        extra = (" promised" if label == "apply_credit" and kwargs.get("goodwill") is None
                 else " goodwill" if label == "apply_credit" else "")
        rl = " + return label" if out.get("return_label") else ""
        return f"${float(amt):g}{extra}{rl}: {out['status']}"
    if label == "limit_gate":
        tier, kind, amount = args[:3]
        return f"{kind} ${amount:g} vs {tier} limit ${out[1]}: {out[0]}" if out[1] else f"{kind}: no limit"
    if label == "goodwill_cap":
        return "under cap: written" if out[0] else f"cap reached ({out[1]} given): refused"
    if label == "create_case":
        return f"{args[2]}"
    if label == "escalate":
        return kwargs.get("who", "senior agent")
    if label == "schedule_callback":
        return f"{args[3] if len(args) > 3 else kwargs.get('who', 'senior agent')}, {args[2]} h"
    if label == "record_promise":
        kept = kwargs["kept"] if "kept" in kwargs else args[2]
        return f"{getattr(args[1], 'text', args[1])}: {'kept' if kept else 'open'}"
    if label == "open_ticket":
        team, title = args[2], args[3]
        src = kwargs.get("source", args[6] if len(args) > 6 else "routing")
        return f"{team}: {title} ({'fulfilment request' if src == 'fulfilment' else 'ticket'})"
    if label == "emails.build":
        return f"template {out[0]}"
    if label == "check_input":
        notes = {"prompt_injection": "possible injection noted"}
        flags = [notes.get(f, f"{f} redacted") for f in out.get("flags", [])]
        return "; ".join(flags) if flags else "clean"
    if label == "agent.investigate":
        a = (args[0].plan.notes or {}).get("agent", {})
        return f"{a.get('outcome')}: {a.get('steps')} read call(s), accepted {a.get('accepted') or 'none'}"
    if label == "agent.check_plan":
        acc, dropped = out
        return (f"accepted {[a['kind'] for a in acc] or 'none'}"
                + (f"; dropped {'; '.join(f'{(a or {}).get(chr(107)+chr(105)+chr(110)+chr(100))}: {w}' for a, w in dropped)}"
                   if dropped else ""))
    if label.startswith("read."):
        if isinstance(out, dict) and out.get("error"):
            return out["error"]
        if label == "read.order_details":
            return f"{out['order']['id']} {out['order']['item']}"
        if label == "read.search_policy":
            return ", ".join(h["title"] for h in out) or "none"
        return f"{len(out)} row(s)"
    if label == "signals.extract":
        return f"{out['sentiment']}; causes {out['root_causes']}; wants {out['wants']}"
    if label == "search_policy":
        return ", ".join(p["title"] for p in out) or "none"
    if label == "get_order_details":
        if not out:
            return "no order"
        return (f"{'delivered' if out['delivered'] else 'in transit'}, {out['days_late']} day(s) past promised"
                if out["days_late"] is not None else "dates unknown")
    if label == "recent_episodes":
        return f"{len(out)} episode(s)"
    if label == "write_episode":
        return "written" if out else "skipped"
    if label == "check_personal":
        return "ok" if out[1]["ok"] else "sentence dropped"
    return ""


STACK = []   # hooked calls in progress, so a gate or ticket opened INSIDE a tool is shown under it


def hook(mod, attr, stage, label):
    orig = getattr(mod, attr)

    def wrapped(*args, **kwargs):
        parent = STACK[-1] if STACK else None
        entry = None
        if label not in ("queue_email", "fulfilment_tickets"):
            where = stage if parent in (None, "fulfilment_tickets", "queue_email") else f"inside {parent}"
            entry = {"stage": where, "tool": label, "result": ""}
            LOG.append(entry)      # logged on entry, so the order is the order of calls
        STACK.append(label)
        try:
            out = orig(*args, **kwargs)
        finally:
            STACK.pop()
        if entry is not None:
            try:
                entry["result"] = _outcome(label, args, kwargs, out)
            except Exception as e:  # the map must never change what the agent does
                entry["result"] = f"(not summarised: {type(e).__name__})"
        return out
    setattr(mod, attr, wrapped)


for h in HOOKS:
    hook(*h)


def run():
    db.reset_db()
    cases = []
    for c in GOLDEN:
        LOG.clear()
        eid = db.add_event(c["customer_id"], c["order_id"], c["trigger"], c["text"], c["score"], c.get("survey_type"),
                           c.get("photo", False))
        with agent_behind.forced(bool(c.get("agent"))):
            r = agent.run(eid)
        rows = [s["step"][len("Decide ("):].split(")")[0] for s in memory.get_trace(eid) if s["step"].startswith("Decide (")]
        decisions = [s["step"][len("Decide ("):].replace("):", "", 1) + f": {s['detail']}"
                     for s in memory.get_trace(eid) if s["step"].startswith("Decide (")]
        cases.append({"id": c["id"], "customer": db.get_customer(c["customer_id"])["name"],
                      "message": c["text"], "photo": bool(c.get("photo")), "agent_on": bool(c.get("agent")),
                      "rows": list(dict.fromkeys(rows)) or ["none"], "decisions": decisions,
                      "steps": list(LOG), "lane": r["lane"], "email": r["email"]["kind"],
                      "expect_lane": c["expect_lane"], "expect_email": c["expect_email"],
                      "actions": [a["kind"] for a in r["actions"]]})
    return cases


ACTION_TOOLS = ["agent.investigate", "apply_credit", "issue_refund", "send_replacement", "create_case", "escalate", "schedule_callback",
                "record_promise", "limit_gate", "goodwill_cap"]


def markdown(cases):
    L = ["# Use case to tool map", "",
         "Generated by `scripts/gen_tool_map.py` from an offline run of the golden set (mock mode, clock fixed at "
         "19 Dec 2026 10:00, fresh database). Do not edit by hand: re-run the script.", "",
         "Every case runs the same stages. Stages 2 to 5 and 8 to 9 call the same steps for every case; what differs "
         "is which decision rows fire in stage 6 and therefore which action tools are hit.", "",
         "## Matrix: cases against action tools", "",
         "Numbers are how many times the case hit the tool. `limit_gate` and `goodwill_cap` are checks inside the "
         "money tools, not tools the decision table calls. `agent.investigate` is the agent behind the rules: it runs "
         "only for cases marked as agent cases (A01 to A06) when no row acts, and the number in brackets is how many "
         "read tools it called.", "",
         "| Case | Rows fired | " + " | ".join(ACTION_TOOLS) + " | Lane |",
         "|---|---|" + "---|" * len(ACTION_TOOLS) + "---|"]
    for c in cases:
        n = {t: sum(1 for s in c["steps"] if s["tool"] == t) for t in ACTION_TOOLS}
        reads = sum(1 for s in c["steps"] if s["tool"].startswith("read."))
        if reads:
            n["agent.investigate"] = f"1 ({reads} reads)"
        L.append(f"| {c['id']} | {', '.join(c['rows'])} | " + " | ".join(str(n[t] or "") for t in ACTION_TOOLS)
                 + f" | {c['lane']} |")
    L += ["", "## Flow per case", ""]
    for c in cases:
        L += [f"### {c['id']} {c['customer']}", "",
              f"Message: \"{c['message']}\"" + (" (photo attached)" if c["photo"] else "")
              + (" (agent behind the rules on)" if c["agent_on"] else ""), "",
              "Decisions: " + ("; ".join(c["decisions"]) or "none"), "",
              "| # | Stage | Tool or step | Result |", "|---|---|---|---|"]
        for i, s in enumerate(c["steps"], 1):
            L.append(f"| {i} | {s['stage']} | `{s['tool']}` | {s['result']} |")
        ok = c["lane"] == c["expect_lane"] and c["email"] == c["expect_email"]
        L += ["", f"Outcome: lane **{c['lane']}**, email `{c['email']}` "
                  f"({'matches the golden expectation' if ok else 'DIFFERS from expected ' + c['expect_lane'] + ' / ' + c['expect_email']}).", ""]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    cases = run()
    (ROOT / "docs" / "tool-map.md").write_text(markdown(cases))
    (ROOT / "docs" / "tool-map.json").write_text(json.dumps(cases, indent=1))
    print(f"{len(cases)} cases -> docs/tool-map.md, docs/tool-map.json")
