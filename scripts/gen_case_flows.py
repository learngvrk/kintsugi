"""Generate docs/design/case-flows.md: one flow diagram per golden case, from a REAL run of the code.

Each golden case runs in mock mode, in order, on a throwaway database at a fixed "now" (like tests/test_golden.py).
Every tool call is recorded with the decision-table row (or stage) that made it, so the diagrams show what the code
does, not what we think it does. Also writes the tool-usage table: which rows reach each tool, and which tools no
golden case reaches.

    python scripts/gen_case_flows.py          # rewrite the file
    python scripts/gen_case_flows.py --check  # fail if the file is out of date (CI)

Mock mode stands in for the LLM (signals, judge, transcript reading), so a live run can label a message
differently and take a different row. The rows, handlers and tools are the same code either way.
"""
import os
import sys
import tempfile
from collections import defaultdict
from datetime import datetime
from pathlib import Path

os.environ["KINTSUGI_MODE"] = "mock"
os.environ["LANGSMITH_TRACING"] = "false"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["KINTSUGI_DB"] = str(Path(tempfile.mkdtemp()) / "flows.db")

from golden_dataset import GOLDEN  # noqa: E402
from kintsugi import agent, agent_behind, clock, database as db, handlers, rules, tools, workflow  # noqa: E402
import evals  # noqa: E402

OUT = ROOT / "docs" / "design" / "case-flows.md"
FIXED_NOW = datetime(2026, 12, 19, 10, 0, 0)

AGENT_TOOLS = ["agent.list_orders", "agent.order_details", "agent.payments", "agent.past_contacts", "agent.search_policy",
               "agent.account_history"]   # the agent's read tools (kintsugi/agent_behind.py), recorded by name
READ_TOOLS = {"get_order_details", *AGENT_TOOLS}
TOOL_NAMES = ["get_order_details", "apply_credit", "issue_refund", "refund_duplicate_charge", "send_replacement", "create_case", "escalate",
              "schedule_callback", "record_promise", "open_ticket", "fulfilment_tickets"]

calls, stage, ran = [], ["context"], []     # tool calls; who is calling; handlers run, in order


def _wrap_tool(name, fn):
    def inner(*a, **k):
        r = fn(*a, **k)
        status = r.get("status") if isinstance(r, dict) else None
        amount = r.get("amount") if isinstance(r, dict) else None
        calls.append({"tool": name, "by": stage[-1], "status": status, "amount": amount})
        return r
    return inner


def _wrap_handler(name, fn):
    def inner(run, row, *rest):
        key = f"{row['id']}|{name}|{len(ran)}"
        ran.append(key)
        stage.append(key)
        try:
            return fn(run, row, *rest)
        finally:
            stage.pop()
    return inner


def _wrap_stage(label, fn):
    def inner(*a, **k):
        stage.append(label)
        try:
            return fn(*a, **k)
        finally:
            stage.pop()
    return inner


def hook():
    for n in TOOL_NAMES:
        setattr(tools, n, _wrap_tool(n, getattr(tools, n)))
    for n, fn in list(handlers.HANDLERS.items()):
        handlers.HANDLERS[n] = _wrap_handler(n, fn)
    workflow.apply_judgment = _wrap_stage("judge", workflow.apply_judgment)
    orig_call = agent_behind.ReadTools.call

    def agent_call(self, name, args):
        r = orig_call(self, name, args)
        calls.append({"tool": f"agent.{name}", "by": stage[-1], "status": None, "amount": None})
        return r
    agent_behind.ReadTools.call = agent_call
    tools.fulfilment_tickets = _wrap_stage("close", tools.fulfilment_tickets)


def run_all():
    clock.now = lambda: FIXED_NOW
    db.reset_db()
    out = []
    for case in GOLDEN:
        del calls[:], ran[:]
        stage[:] = ["context"]
        eid, r = evals.run_case(case)
        stage[:] = ["close"]
        out.append({"case": case, "result": r, "calls": list(calls), "ran": list(ran),
                    "customer": db.get_customer(case["customer_id"]),
                    "email": (db.get_outbox(eid) or [{}])[0].get("kind")})
    return out


def esc(text):
    return str(text).replace('"', "'").replace("<", "‹").replace(">", "›").replace("$", "＄")


def short_text(t, n=70):
    t = (t or "").strip().replace("\n", " ")
    return (t[:n] + "…") if len(t) > n else (t or "(no comment)")


LANE = {"auto_resolved": "Auto-resolved", "actions_created": "Actions created",
        "waiting_on_customer": "Waiting on customer", "needs_human": "Needs human"}


def flow(item):
    c, r, cust = item["case"], item["result"], item["customer"]
    s = r["signals"]
    lines = ["```mermaid", "flowchart LR",
             "  classDef code fill:#FFFFFF,stroke:#1C1B22,color:#1C1B22",
             "  classDef llm fill:#FFF4CC,stroke:#8A6A12,color:#1C1B22",
             "  classDef tool fill:#E8EEF6,stroke:#4A6A8A,color:#1C1B22",
             "  classDef lane fill:#F6EBC8,stroke:#C9A227,color:#1C1B22"]
    trig = f"{c['trigger']}" + (f" {c['score']}/5" if c.get("score") else "") + (" + photo" if c.get("photo") else "")
    lines.append(f'  IN["{esc(cust["name"])} · {cust["tier"]}<br/>{esc(trig)}<br/>“{esc(short_text(c["text"]))}”"]:::code')
    lines.append('  CTX["Context<br/>get_order_details (read)"]:::tool')
    lines.append("  IN --> CTX")
    if r.get("rows") == ["D0"]:
        lines.append('  D0["D0: 4-5 with no comment<br/>no LLM call"]:::code')
        lines.append("  CTX --> D0")
        last = "D0"
    else:
        causes = ", ".join(s.get("root_causes", []))
        wants = ", ".join(s.get("wants", []))
        parts = [f"{s.get('sentiment')} · causes: {causes}", f"wants: {wants} · churn: {s.get('churn_risk')}"]
        if s.get("deadline"):
            parts.append(f"date: {s['deadline']}")
        lines.append(f'  SIG["Signals (LLM)<br/>{"<br/>".join(esc(p) for p in parts)}"]:::llm')
        lines.append("  CTX --> SIG")
        prev = "SIG"
        by_row = defaultdict(list)
        for k in item["calls"]:
            if "|" in k["by"]:
                by_row[k["by"]].append(k)
        rows_done = []
        for i, key in enumerate(item["ran"]):
            row, handler, _ = key.split("|")
            nid = f"R{i}"
            lines.append(f'  {nid}["{row}<br/>{handler}"]:::code')
            lines.append(f"  {prev} --> {nid}")
            for j, k in enumerate(by_row.get(key, [])):
                tid = f"{nid}T{j}"
                amt = f" ＄{k['amount']:g}" if k.get("amount") else ""
                lines.append(f'  {tid}(["{k["tool"]}{amt}<br/>{k["status"] or "done"}"]):::tool')
                lines.append(f"  {nid} -.-> {tid}")
            prev = nid
            rows_done.append(row)
        if not rows_done:
            lines.append('  NONE["no row acted"]:::code')
            lines.append(f"  {prev} --> NONE")
            prev = "NONE"
        j = r.get("judge") or {}
        jtxt = f"priority {j.get('priority', 'normal')}"
        if j.get("callback"):
            jtxt += " · callback"
        if j.get("human_review"):
            jtxt += " · human review"
        lines.append(f'  JUDGE["Judge (LLM, caution only)<br/>{jtxt}"]:::llm')
        lines.append(f"  {prev} --> JUDGE")
        for n, k in enumerate(x for x in item["calls"] if x["by"] == "judge"):
            lines.append(f'  JT{n}(["{k["tool"]}<br/>{k["status"] or "done"}"]):::tool')
            lines.append(f"  JUDGE -.-> JT{n}")
        last = "JUDGE"
    tickets = sum(1 for k in item["calls"] if k["tool"] == "open_ticket")
    lines.append(f'  CLOSE["Close<br/>email: {item["email"]}<br/>{tickets} ticket(s) routed"]:::code')
    lines.append(f'  LANE["{LANE[r["lane"]]}"]:::lane')
    lines.append(f"  {last} --> CLOSE --> LANE")
    lines.append("```")
    return "\n".join(lines)


def usage_table(items):
    reached = defaultdict(set)
    for it in items:
        for k in it["calls"]:
            reached[k["tool"]].add(k["by"].split("|")[0] + f" ({it['case']['id']})")
    out = ["| Tool | Kind | Reached by (row or stage, golden case) |", "|---|---|---|"]
    for n in TOOL_NAMES + AGENT_TOOLS:
        kind = "read" if n in READ_TOOLS else "write"
        who = sorted(reached.get(n, []))
        out.append(f"| `{n}` | {kind} | " + (", ".join(who) if who else "**not reached by any golden case**") + " |")
    return "\n".join(out)


def render(items):
    head = ["# Golden cases as flows", "",
            "*Generated by `scripts/gen_case_flows.py` from a mock run of every golden case at a fixed \"now\" "
            "(19 Dec 2026, 10:00). Do not edit by hand; CI fails if this file is out of date.*", "",
            "How to read a diagram: white boxes are code, yellow boxes call the LLM in live mode (keyword stand-ins "
            "here), blue rounded boxes are tool calls with their result, the gold box is the lane. Each decision-table "
            "row shows the handler it ran; the dotted lines are the tools that handler called. The judge's tools "
            "(if it added a callback or a review) hang off the judge.", "",
            "Mock caveat: live, the LLM may label a message differently and take a different row (see the review's "
            "failure classes 4 and 5). The rows, handlers and tools are the same code.", "",
            "## Which rows reach which tools", "", usage_table(items), "",
            "`get_order_details` runs for every case while the context is built. `fulfilment_tickets` runs at close "
            "for every case and calls `open_ticket` only when a team must act; handlers also open tickets for the "
            "cases and escalations they create.", ""]
    body = []
    for it in items:
        c, r = it["case"], it["result"]
        body += [f"## {c['id']} · {it['customer']['name']}", "",
                 f"Rows matched (incl. reasons such as D6b): {', '.join(r.get('rows') or ['none'])} · "
                 f"lane **{LANE[r['lane']]}** · "
                 f"expected {LANE[c['expect_lane']]}", "", flow(it), ""]
    return "\n".join(head + body).rstrip() + "\n"


if __name__ == "__main__":
    hook()
    text = render(run_all())
    if "--check" in sys.argv:
        if not OUT.exists() or OUT.read_text() != text:
            sys.exit("docs/design/case-flows.md is out of date: run python scripts/gen_case_flows.py")
        print("docs/design/case-flows.md is up to date")
    else:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(text)
        print(f"wrote {OUT.relative_to(ROOT)}")
