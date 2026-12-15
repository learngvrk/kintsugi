"""Kintsugi agent loop: guard input -> read context -> read episodic memory -> extract signals -> retrieve policy
-> act -> reply -> guard output -> save decision trace -> write episode.

Memory (see docs/memory.md):
- short-term: a WorkingMemory scratchpad for this one run (this one case). Every step is noted with its reason.
- decision trace: the scratchpad, saved when the run ends, for human review and evals.
- long-term / episodic: one episode per finished case; the next case for the same customer reads it.

mock mode runs a deterministic planner so the demo works offline.
live mode hands the same tools to a LangChain create_agent on Groq (thread_id = case id).
Both paths return the same result dict for the UI and the evals.
"""
from . import config, database as db, memory, retrieval, signals as sig, tools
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


def _plan_and_act(event, ctx, s, policies, version="v2", wm=None, episodes=None):
    """Mock planner: deterministic rules that mirror what the v2 prompt asks the LLM to do.
    version="v1" is a naive baseline (fixes the item only: no promise tracking, no escalation, no memory).
    Each decision is noted in the working memory `wm` with the reason, so it lands in the decision trace."""
    wm = wm or memory.WorkingMemory(event)
    why = lambda step, detail, reason: wm.note(step, detail, why=reason)
    episodes = episodes if version == "v2" else []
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
            why("Decide: keep promise", f"credit ${amt:g}", f"open promise '{p['promise']}' was never kept")
            if r["status"] == "executed":
                tools.mark_promise_kept(cust["id"])
                lines.append(f"you were promised a ${amt:g} credit and we didn't apply it. That's now on your account")
        elif "callback" in p["promise"].lower():
            causes.add("broken_promise")
            why("Decide: flag broken promise", "callback promise still open", f"'{p['promise']}' due {p['due_on']}")

    # 2. Fix the root cause.
    if order and ("damaged_item" in causes or "defective_item" in causes):
        if "refund" in wants:
            r = tools.issue_refund(eid, cust, order["amount"], f"{order['item']} {'/'.join(causes)}")
            results.append(r)
            why("Decide: refund", f"${order['amount']:g}", "item damaged/defective and the customer asked for a refund")
            lines.append(f"I've refunded ${order['amount']:g} to your original payment method" if r["status"] == "executed"
                         else "I've asked a senior teammate to approve a full refund for you today")
        else:
            r = tools.send_replacement(eid, cust, order, "/".join(sorted(causes)))
            results.append(r)
            why("Decide: replace", order["item"], "item damaged/defective, no refund requested")
            lines.append(f"your replacement {order['item'].lower()} is on its way by express shipping, no need to return anything"
                         if r["status"] == "executed" else "a senior teammate is approving an express replacement for you")
    goodwill_cap_hit = False
    if order and "late_delivery" in causes and "delayed_shipment" not in causes and (
            "late" in order["status"] or s["sentiment"] == "negative"):
        given = memory.goodwill_given(episodes) + sum(1 for r in results if r["kind"] == "credit")
        if given >= memory.GOODWILL_CAP:
            goodwill_cap_hit = True
            why("Decide: no more goodwill", "skip late-delivery credit, escalate instead",
                f"episodic memory: {given} goodwill credits already in {memory.GOODWILL_WINDOW_DAYS} days "
                f"(cap {memory.GOODWILL_CAP})")
            lines.append("this is the second late order in a row, and that's not OK. "
                         "I've asked a senior teammate to look at what's going wrong with your deliveries")
        else:
            amt = GOODWILL[tier]
            r = tools.apply_credit(eid, cust, amt, "Late delivery goodwill")
            results.append(r)
            why("Decide: goodwill credit", f"${amt}", f"late delivery, {tier} goodwill; "
                f"{given} goodwill credit(s) so far, under the cap of {memory.GOODWILL_CAP}")
            if r["status"] == "executed":
                lines.append(f"I've added a ${amt} credit for the late delivery")
    if order and "delayed_shipment" in causes:
        results.append(tools.create_case(eid, cust, f"Carrier trace for {order['id']}",
                                         f"{order['item']} delayed; customer needs it soon ({s['urgency']} urgency).",
                                         priority="high" if s["urgency"] == "high" else "normal"))
        why("Decide: carrier trace", order["id"], "shipment still in transit and delayed")
        lines.append("I've opened a carrier trace and we'll send you a tracking update within 24 hours"
                     + (", with express re-ship if it won't make your date" if s["urgency"] == "high" else ""))

    # 3. Escalate repeat contacts / churn risk / broken promises.
    reasons = [r for r, hit in [(f"{ctx['repeat_contacts']} repeat contacts", ctx["repeat_contacts"] >= 2),
                                ("high churn risk", s["churn_risk"] == "high"),
                                ("broken promise to a Gold customer", "broken_promise" in causes and tier == "Gold"),
                                ("goodwill cap reached (episodic memory)", goodwill_cap_hit)] if hit]
    if version == "v2" and reasons:
        summary = (f"{cust['name']} ({tier}, ${cust['lifetime_spend']:,.0f} lifetime). "
                   f"{ctx['repeat_contacts']} prior contacts on {order['id'] if order else 'account'}. "
                   f"Causes: {', '.join(sorted(causes))}. Churn risk {s['churn_risk']}. Wants: {', '.join(sorted(wants))}.")
        if goodwill_cap_hit:
            summary += f" Kintsugi already gave {memory.goodwill_given(episodes)} goodwill credits in 30 days; needs a root-cause look."
        results.append(tools.escalate(eid, cust, summary))
        who = "supervisor" if tier == "Gold" else "senior agent"
        why("Decide: escalate + callback", who, "; ".join(reasons))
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
        why("Decide: log case", "Review feedback", "negative but no rule matched a concrete fix")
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
            f"Past recoveries (episodic memory): {[e['summary'] for e in ctx.get('episodes', [])]}\n"
            f"Open promises: {ctx['open_promises']}\nSignals: {s}\nPolicy: {policies}\n"
            f"Message ({event['trigger']}): {event['text']}")
    out = agent.invoke({"messages": [{"role": "user", "content": user}]},
                       {"configurable": {"thread_id": f"case-{eid}"}})
    return results, out["messages"][-1].content


def pick_lane(results, blocked):
    if blocked or any(r["status"] == "pending_approval" for r in results):
        return "needs_human"
    if any(r["kind"] in ("case", "callback") for r in results):
        return "actions_created"
    return "auto_resolved"


def run(event_id, prompt_version="v2", use_memory=True):
    """One autonomous run for one case. `use_memory=False` switches episodic memory off (eval ablation)."""
    event = db.get_event(event_id)
    wm = memory.WorkingMemory(event)          # short-term memory: starts empty for every case
    wm.note("Trigger", f"{event['trigger']} from {event['customer_id']} on {event['order_id'] or 'account'}"
            + (f", score {event['score']}/5" if event["score"] else ""), data={"text": event["text"]})

    guard = check_input(event["text"])
    wm.note("Input guardrail", f"flags={guard['flags'] or 'none'}; blocked={guard['blocked']}",
            why="prompt injection pattern found" if guard["blocked"] else None)

    ctx = wm.remember("context", build_context(event))
    c = ctx["customer"]
    wm.note("Lookup customer data", f"{c['name']} | {c['tier']} | ${c['lifetime_spend']:,.0f} spend | "
                                    f"{ctx['repeat_contacts']} prior contacts | {len(ctx['open_promises'])} open promises")

    episodes = memory.recent_episodes(c["id"]) if use_memory else []
    ctx["episodes"] = wm.remember("episodes", episodes)
    wm.note("Read episodic memory",
            (f"{len(episodes)} past case(s) in {memory.EPISODE_LOOKBACK_DAYS} days, "
             f"{memory.goodwill_given(episodes)} goodwill credit(s) in {memory.GOODWILL_WINDOW_DAYS} days"
             if use_memory else "memory OFF (ablation)"),
            data=[e["summary"] for e in episodes] or None)

    if guard["blocked"]:
        aid = tools.escalate(event_id, c, f"Blocked message (possible prompt injection). Flags: {guard['flags']}. "
                                          f"Redacted text: {guard['text']}")
        wm.note("Stopped", "Routed to human; no tools run", why="input guardrail blocked the message")
        result = {"signals": {"sentiment": "unknown", "root_causes": ["security_flag"], "wants": ["unknown"],
                              "urgency": "medium", "churn_risk": "unknown", "strength": 0},
                  "policies": [], "actions": [aid], "reply": None, "lane": "needs_human",
                  "guard_in": guard, "guard_out": None, "context": _ctx_brief(ctx), "mode": config.mode_label(),
                  "prompt_version": prompt_version}
        return _close(event, wm, result)

    s = wm.remember("signals", sig.extract(guard["text"], event.get("score")))
    wm.note("Signals", f"{s['sentiment']} ({s['strength']}/5), causes={s['root_causes']}, wants={s['wants']}, "
                       f"urgency={s['urgency']}, churn={s['churn_risk']}")

    query = f"{' '.join(s['root_causes'])} {' '.join(s['wants'])} {guard['text']}".replace("_", " ")
    policies = wm.remember("policies", retrieval.search_policy(query, k=3))
    wm.note("Retrieve policy", ", ".join(f"{p['title']} ({p['score']})" for p in policies) or "none")

    if config.is_live():
        try:
            results, reply = _live_agent(event, ctx, s, policies, prompt_version)
            wm.note("Live agent", f"LLM chose {len(results)} tool call(s)")
        except Exception as e:
            wm.note("Live agent failed, using mock", str(e)[:120])
            results, reply = _plan_and_act(event, ctx, s, policies, prompt_version, wm, episodes)
    else:
        results, reply = _plan_and_act(event, ctx, s, policies, prompt_version, wm, episodes)
    for r in results:
        wm.note("Tool: " + r["kind"], f"{r['status']}" + (f" ${r['amount']:g} (limit ${r['tier_limit']})"
                                                           if r.get("amount") else ""),
                why="above tier limit, waiting for staff" if r["status"] == "pending_approval" and r.get("amount") else None)

    executed = {float(r["amount"]) for r in results if r.get("amount") and r["status"] == "executed"}
    guard_out = check_output(reply or "", executed | _promise_amounts(ctx))
    wm.note("Output guardrail", "ok" if guard_out["ok"] else "; ".join(guard_out["issues"]))
    if not guard_out["ok"]:
        reply = f"Hi {c['name'].split()[0]}, thanks for reaching out. A teammate is reviewing this and will reply shortly."
    wm.note("Reply drafted", reply or "-")

    result = {"signals": s, "policies": policies, "actions": results, "reply": reply,
              "lane": pick_lane(results, False), "guard_in": guard, "guard_out": guard_out,
              "context": _ctx_brief(ctx), "mode": config.mode_label(), "prompt_version": prompt_version}
    return _close(event, wm, result, write_episode=use_memory)


def _close(event, wm, result, write_episode=True):
    """End of run: lane decided, short-term memory saved as the decision trace, episode written."""
    wm.note("Lane", result["lane"])
    if write_episode:
        eid = memory.write_episode(event, result)
        wm.note("Write episodic memory", f"episode #{eid} for {event['customer_id']}")
    result["trace"] = wm.as_pairs()
    wm.save(result["lane"], result["mode"], result.get("prompt_version", "-"))
    db.finish_event(event["id"], result["lane"], result)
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


def process_new(prompt_version="v2", use_memory=True):
    return [run(e["id"], prompt_version, use_memory) for e in reversed(db.get_events("new"))]


def run_story(prompt_version="v2", use_memory=True):
    """The ordered memory story from docs/memory.md: Case 1 then Case 2 for the same customer."""
    return [run(db.add_event(*ev[:3], ev[4], ev[3]), prompt_version, use_memory) for ev in db.STORY]
