"""Kintsugi agent loop: guard input -> read context -> extract signals -> retrieve policy -> act -> reply -> guard output.

mock mode runs a deterministic planner so the demo works offline.
live mode hands the same tools to a LangChain create_agent on Groq (with a per-customer checkpointer
for short-term memory). Both paths return the same result dict for the UI and the evals.
"""
from . import config, database as db, retrieval, signals as sig, tools
from .config import TIER_LIMITS
from .guardrails import check_input, check_output

GOODWILL = {"Gold": 25, "Silver": 15, "Bronze": 10}


def build_context(event):
    customer = db.get_customer(event["customer_id"])
    order = db.get_order(event["order_id"]) if event.get("order_id") else None
    history = db.get_interactions(customer["id"])
    same_issue = [h for h in history if order and h["order_id"] == order["id"]]
    return {"customer": customer, "order": order, "history": history,
            "repeat_contacts": len(same_issue), "open_promises": db.get_open_promises(customer["id"])}


def _plan_and_act(event, ctx, s, policies, version="v2"):
    """Mock planner: deterministic rules that mirror what the v2 prompt asks the LLM to do.
    version="v1" is a naive baseline (fixes the item only: no promise tracking, no escalation)."""
    eid, cust, order = event["id"], ctx["customer"], ctx["order"]
    tier, first = cust["tier"], cust["name"].split()[0]
    results, lines = [], []
    causes, wants = set(s["root_causes"]), set(s["wants"])

    # 1. Keep broken promises first.
    for p in (ctx["open_promises"] if version == "v2" else []):
        if "credit" in p["promise"].lower():
            amt = float("".join(ch for ch in p["promise"] if ch.isdigit() or ch == ".") or 10)
            r = tools.apply_credit(eid, cust, amt, f"Honouring promise: {p['promise']}")
            results.append(r)
            if r["status"] == "executed":
                tools.mark_promise_kept(cust["id"])
                lines.append(f"you were promised a ${amt:g} credit and we didn't apply it. That's now on your account")
        elif "callback" in p["promise"].lower():
            causes.add("broken_promise")

    # 2. Fix the root cause.
    if order and ("damaged_item" in causes or "defective_item" in causes):
        if "refund" in wants:
            r = tools.issue_refund(eid, cust, order["amount"], f"{order['item']} {'/'.join(causes)}")
            results.append(r)
            lines.append(f"I've refunded ${order['amount']:g} to your original payment method" if r["status"] == "executed"
                         else "I've asked a senior teammate to approve a full refund for you today")
        else:
            r = tools.send_replacement(eid, cust, order, "/".join(sorted(causes)))
            results.append(r)
            lines.append(f"your replacement {order['item'].lower()} is on its way by express shipping, no need to return anything"
                         if r["status"] == "executed" else "a senior teammate is approving an express replacement for you")
    if order and "late_delivery" in causes and "delayed_shipment" not in causes and (
            "late" in order["status"] or s["sentiment"] == "negative"):
        amt = GOODWILL[tier]
        r = tools.apply_credit(eid, cust, amt, "Late delivery goodwill")
        results.append(r)
        if r["status"] == "executed":
            lines.append(f"I've added a ${amt} credit for the late delivery")
    if order and "delayed_shipment" in causes:
        results.append(tools.create_case(eid, cust, f"Carrier trace for {order['id']}",
                                         f"{order['item']} delayed; customer needs it soon ({s['urgency']} urgency).",
                                         priority="high" if s["urgency"] == "high" else "normal"))
        lines.append("I've opened a carrier trace and we'll send you a tracking update within 24 hours"
                     + (", with express re-ship if it won't make your date" if s["urgency"] == "high" else ""))

    # 3. Escalate repeat contacts / churn risk / broken promises.
    if version == "v2" and (ctx["repeat_contacts"] >= 2 or s["churn_risk"] == "high"
                           or ("broken_promise" in causes and tier == "Gold")):
        summary = (f"{cust['name']} ({tier}, ${cust['lifetime_spend']:,.0f} lifetime). "
                   f"{ctx['repeat_contacts']} prior contacts on {order['id'] if order else 'account'}. "
                   f"Causes: {', '.join(sorted(causes))}. Churn risk {s['churn_risk']}. Wants: {', '.join(sorted(wants))}.")
        results.append(tools.escalate(eid, cust, summary))
        who = "supervisor" if tier == "Gold" else "senior agent"
        cb = tools.schedule_callback(eid, cust, 24, who)
        results.append(cb)
        lines.append(f"a {who} will call you personally before {cb['when']}")

    # 4. Positive / neutral feedback with nothing to fix.
    if s["sentiment"] != "negative" and not results:
        if s["sentiment"] == "positive":
            return results, f"Hi {first}, thank you for taking the time to share this! I've passed your feedback on to the team."
        return results, f"Hi {first}, thanks for the feedback. I've shared your note about delivery speed with our logistics team."

    if not lines:
        results.append(tools.create_case(eid, cust, "Review feedback", event["text"][:120]))
        lines.append("I've logged this with our team so we can look into it")

    apology = "I'm really sorry about this" if s["sentiment"] == "negative" else "Thanks for letting us know"
    reply = f"Hi {first}, {apology[0].lower() + apology[1:] if apology.startswith('T') else apology}. " + ". ".join(l[0].upper() + l[1:] for l in lines) + "."
    return results, reply


def _live_agent(event, ctx, s, policies, prompt_version):  # pragma: no cover - needs keys
    """Real agent: same tools, LLM decides. Kept small so the squad can extend it."""
    from langchain.agents import create_agent
    from langchain.tools import tool
    from langchain_groq import ChatGroq
    from langgraph.checkpoint.memory import InMemorySaver

    eid, cust, order = event["id"], ctx["customer"], ctx["order"]
    results = []

    @tool
    def issue_refund(amount: float, reason: str) -> dict:
        """Refund the customer to their original payment method."""
        r = tools.issue_refund(eid, cust, amount, reason); results.append(r); return r

    @tool
    def send_replacement(reason: str) -> dict:
        """Ship a free express replacement of the order item."""
        r = tools.send_replacement(eid, cust, order, reason); results.append(r); return r

    @tool
    def apply_credit(amount: float, reason: str) -> dict:
        """Add store credit to the customer's account."""
        r = tools.apply_credit(eid, cust, amount, reason); results.append(r); return r

    @tool
    def create_case(title: str, summary: str, priority: str = "normal") -> dict:
        """Open a follow-up case for the team."""
        r = tools.create_case(eid, cust, title, summary, priority); results.append(r); return r

    @tool
    def escalate(summary: str) -> dict:
        """Escalate to a senior human with a written summary."""
        r = tools.escalate(eid, cust, summary); results.append(r); return r

    @tool
    def schedule_callback(within_hours: int, who: str = "senior agent") -> dict:
        """Schedule a phone callback."""
        r = tools.schedule_callback(eid, cust, within_hours, who); results.append(r); return r

    agent = create_agent(
        model=ChatGroq(model=config.GROQ_MODEL, api_key=config.GROQ_API_KEY, temperature=0),
        tools=[issue_refund, send_replacement, apply_credit, create_case, escalate, schedule_callback],
        system_prompt=__import__("kintsugi.prompts", fromlist=["PROMPTS"]).PROMPTS[prompt_version],
        checkpointer=InMemorySaver(),
    )
    user = (f"Customer: {cust}\nOrder: {order}\nRepeat contacts: {ctx['repeat_contacts']}\n"
            f"Open promises: {ctx['open_promises']}\nSignals: {s}\nPolicy: {policies}\n"
            f"Message ({event['trigger']}): {event['text']}")
    out = agent.invoke({"messages": [{"role": "user", "content": user}]},
                       {"configurable": {"thread_id": cust["id"]}})
    return results, out["messages"][-1].content


def pick_lane(results, blocked):
    if blocked or any(r["status"] == "pending_approval" for r in results):
        return "needs_human"
    if any(r["kind"] in ("case", "callback") for r in results):
        return "actions_created"
    return "auto_resolved"


def run(event_id, prompt_version="v2"):
    event = db.get_event(event_id)
    trace = []
    guard = check_input(event["text"])
    trace.append(("Input guardrail", f"flags={guard['flags'] or 'none'}; blocked={guard['blocked']}"))

    ctx = build_context(event)
    c = ctx["customer"]
    trace.append(("Context", f"{c['name']} | {c['tier']} | ${c['lifetime_spend']:,.0f} spend | "
                             f"{ctx['repeat_contacts']} prior contacts | {len(ctx['open_promises'])} open promises"))

    if guard["blocked"]:
        aid = tools.escalate(event_id, c, f"Blocked message (possible prompt injection). Flags: {guard['flags']}. "
                                          f"Redacted text: {guard['text']}")
        result = {"signals": {"sentiment": "unknown", "root_causes": ["security_flag"], "wants": ["unknown"],
                              "urgency": "medium", "churn_risk": "unknown", "strength": 0},
                  "policies": [], "actions": [aid], "reply": None, "lane": "needs_human",
                  "guard_in": guard, "guard_out": None, "trace": trace + [("Stopped", "Routed to human; no tools run")],
                  "context": _ctx_brief(ctx), "mode": config.mode_label()}
        db.finish_event(event_id, "needs_human", result)
        return result

    s = sig.extract(guard["text"], event.get("score"))
    trace.append(("Signals", f"{s['sentiment']} ({s['strength']}/5), causes={s['root_causes']}, wants={s['wants']}, "
                             f"urgency={s['urgency']}, churn={s['churn_risk']}"))

    query = f"{' '.join(s['root_causes'])} {' '.join(s['wants'])} {guard['text']}".replace("_", " ")
    policies = retrieval.search_policy(query, k=3)
    trace.append(("Retrieve policy", ", ".join(f"{p['title']} ({p['score']})" for p in policies) or "none"))

    if config.is_live():
        try:
            results, reply = _live_agent(event, ctx, s, policies, prompt_version)
        except Exception as e:
            trace.append(("Live agent failed, using mock", str(e)[:120]))
            results, reply = _plan_and_act(event, ctx, s, policies, prompt_version)
    else:
        results, reply = _plan_and_act(event, ctx, s, policies, prompt_version)
    for r in results:
        trace.append(("Tool: " + r["kind"], f"{r['status']}" + (f" ${r['amount']:g} (limit ${r['tier_limit']})"
                                                                  if r.get("amount") else "")))

    executed = {float(r["amount"]) for r in results if r.get("amount") and r["status"] == "executed"}
    guard_out = check_output(reply or "", executed | _promise_amounts(ctx))
    trace.append(("Output guardrail", "ok" if guard_out["ok"] else "; ".join(guard_out["issues"])))
    if not guard_out["ok"]:
        reply = f"Hi {c['name'].split()[0]}, thanks for reaching out. A teammate is reviewing this and will reply shortly."

    lane = pick_lane(results, False)
    result = {"signals": s, "policies": policies, "actions": results, "reply": reply, "lane": lane,
              "guard_in": guard, "guard_out": guard_out, "trace": trace, "context": _ctx_brief(ctx),
              "mode": config.mode_label(), "prompt_version": prompt_version}
    db.finish_event(event_id, lane, result)
    return result


def _promise_amounts(ctx):
    out = set()
    for p in ctx["open_promises"]:
        digits = "".join(ch for ch in p["promise"] if ch.isdigit() or ch == ".")
        if digits:
            out.add(float(digits))
    return out


def _ctx_brief(ctx):
    return {"customer": ctx["customer"], "order": ctx["order"], "repeat_contacts": ctx["repeat_contacts"],
            "open_promises": ctx["open_promises"],
            "history": [{k: h[k] for k in ("channel", "summary", "created_at")} for h in ctx["history"]]}


def process_new(prompt_version="v2"):
    return [run(e["id"], prompt_version) for e in reversed(db.get_events("new"))]
