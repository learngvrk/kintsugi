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
import re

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


PROMISE_RX = re.compile(r"(?:I'll|I will|we'll|we will)\s+(?:add|apply|give you|credit you)\s+(?:a\s+)?\$(\d+(?:\.\d+)?)\s+credit",
                        re.I)


def _amount(text, default=10.0):
    m = re.search(r"\$(\d+(?:\.\d+)?)", text)
    return float(m.group(1)) if m else default


def promises_in_transcripts(ctx):
    """Read the free-text call/chat/email transcripts for credits an agent promised (mock stand-in for the LLM
    reading them). Skips promises already recorded as kept. A rules engine on structured fields never sees these."""
    kept = {p["promise"] for p in db.q("SELECT promise FROM promises WHERE customer_id=? AND kept=1",
                                       (ctx["customer"]["id"],))}
    found = []
    for h in ctx["history"]:
        for amt in PROMISE_RX.findall(h.get("transcript") or ""):
            text = f"Apply ${float(amt):g} credit (promised on {h['channel']}, {h['created_at'][:10]})"
            if text not in kept:
                found.append({"id": None, "promise": text, "due_on": None, "source": f"{h['channel']} transcript"})
    return found


def _rules_engine(event, ctx, wm):
    """Rules-only baseline: structured fields only (order status, survey score, promise table, repeat count, tier).
    No reading of free text, so it misses promises made in a call and churn signals in the survey reply."""
    eid, cust, order = event["id"], ctx["customer"], ctx["order"]
    first, tier = cust["name"].split()[0], cust["tier"]
    rule = lambda name, detail, reason: wm.note("Decide (rule): " + name, detail, why=reason)
    results, lines = [], []
    for p in ctx["open_promises"]:
        if "credit" in p["promise"].lower():
            amt = _amount(p["promise"])
            results.append(tools.apply_credit(eid, cust, amt, f"Promise table: {p['promise']}", goodwill=None))
            rule("promise table", f"credit ${amt:g}", "R1: open row in the promises table")
            lines.append(f"we've applied the ${amt:g} credit we promised")
    if order and "damaged" in order["status"]:
        results.append(tools.send_replacement(eid, cust, order, "status=delivered_damaged"))
        rule("damaged order", "replace", "R2: order status = delivered_damaged")
        lines.append("a replacement is on its way")
    if order and order["status"] == "delivered_late":
        amt = GOODWILL[tier]
        # the rules baseline reads no memory, so the cap gate sees no earlier credits
        results.append(tools.apply_credit(eid, cust, amt, "status=delivered_late",
                                          goodwill={"episodes": [], "scope": "account"}))
        rule("late order", f"credit ${amt}", f"R3: order status = delivered_late -> {tier} goodwill")
        lines.append(f"we've added a ${amt} credit for the late delivery")
    if order and "delayed" in order["status"]:
        results.append(tools.create_case(eid, cust, f"Carrier trace for {order['id']}", "status=in_transit_delayed"))
        rule("delayed order", "carrier trace", "R4: order status = in_transit_delayed")
        lines.append("we've opened a carrier trace")
    if ctx["repeat_contacts"] >= 2:
        results.append(tools.escalate(eid, cust, f"{ctx['repeat_contacts']} contacts on this order"))
        results.append(tools.schedule_callback(eid, cust, 24))
        rule("repeat contacts", "escalate + callback", "R5: 2+ prior contacts on this order")
        lines.append("a senior agent will call you")
    if not results and (event.get("score") or 5) <= 2:
        results.append(tools.create_case(eid, cust, "Low survey score", f"score {event.get('score')}"))
        rule("low score", "case", "R6: survey score <= 2, no other rule matched")
        lines.append("we've logged your feedback")
    if not lines:
        return results, f"Hi {first}, thank you for your feedback."
    return results, f"Hi {first}, sorry about your experience: " + ", ".join(lines) + "."


ACCOUNT_POLICY = "Goodwill credits on business accounts"


def goodwill_scope(policies):
    """Policy decides how the goodwill cap counts: per profile if the business-account policy was retrieved."""
    return "profile" if any(p["title"] == ACCOUNT_POLICY for p in policies) else "account"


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
    for p in ((ctx["open_promises"] + ctx.get("transcript_promises", [])) if version == "v2" else []):
        if "credit" in p["promise"].lower():
            amt = _amount(p["promise"])
            r = tools.apply_credit(eid, cust, amt, f"Honouring promise: {p['promise']}", goodwill=None)
            results.append(r)
            why("Decide: keep promise", f"credit ${amt:g}",
                f"promise found in the {p['source']} was never kept (not in any structured field)" if p.get("source")
                else f"open promise '{p['promise']}' was never kept")
            if r["status"] == "executed":
                tools.mark_promise_kept(cust["id"], p)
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
    promise_paid = [r for r in results if r["kind"] == "credit" and r["status"] == "executed"]
    if order and "late_delivery" in causes and promise_paid and version == "v2":
        why("Decide: no extra goodwill", "skip late-delivery credit",
            f"the promised ${promise_paid[0]['amount']:g} credit for this late order is applied now; it covers the lateness")
    elif order and "late_delivery" in causes and "delayed_shipment" not in causes and (
            "late" in order["status"] or s["sentiment"] == "negative"):
        scope = goodwill_scope(policies) if version == "v2" else "account"
        account_given = memory.goodwill_given(episodes)
        scope_txt = f"this profile (policy '{ACCOUNT_POLICY}': cap counts per profile)" if scope == "profile" else "this account"
        amt = GOODWILL[tier]
        # The cap is checked inside the apply_credit tool (guardrails.goodwill_gate), the same tool live mode uses.
        r = tools.apply_credit(eid, cust, amt, "Late delivery goodwill", goodwill={"episodes": episodes, "scope": scope})
        if r["status"] == "capped":
            goodwill_cap_hit = True
            why("Decide: no more goodwill", "skip late-delivery credit, escalate instead",
                f"apply_credit refused (goodwill cap): episodic memory shows {r['given']} goodwill credit(s) already "
                f"for {scope_txt} in {memory.GOODWILL_WINDOW_DAYS} days (cap {r['cap']})")
            lines.append("this is the second late delivery in a few weeks, and that's not OK. "
                         "I've asked a senior teammate to look at what's going wrong with your deliveries")
        else:
            given = memory.goodwill_given(episodes, customer_id=cust["id"]) if scope == "profile" else account_given
            results.append(r)
            why("Decide: goodwill credit", f"${amt}", f"late delivery, {tier} goodwill; "
                f"{given} goodwill credit(s) so far for {scope_txt}, under the cap of {memory.GOODWILL_CAP}")
            if r["status"] == "executed":
                lines.append(f"I've added a ${amt} credit for the late delivery")
            others = account_given - memory.goodwill_given(episodes, customer_id=cust["id"])
            if scope == "profile" and others > 0:
                acct = db.account_of(cust["id"])
                results.append(tools.create_case(eid, cust, f"Repeated late deliveries on account {acct}",
                                                 f"Late delivery for {cust['name']}; another profile on {acct} already "
                                                 f"received {others} goodwill credit(s) in {memory.GOODWILL_WINDOW_DAYS} days. "
                                                 "Check the carrier / depot for this account.", priority="high"))
                why("Decide: flag account pattern", f"case for account {acct}",
                    f"episodic memory: another profile on this account got {others} goodwill credits recently "
                    f"(account context); policy '{ACCOUNT_POLICY}': this person still gets their own goodwill")
                lines.append("I can also see this isn't the first late delivery to your company recently, so I've asked "
                             "our team to look into deliveries to your account")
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


def _live_agent(event, ctx, s, policies, prompt_version, results):  # pragma: no cover - needs keys
    """Real agent: same tools, LLM decides. Kept small so the squad can extend it.
    `results` is filled in as tools run, so the caller still sees executed actions if the loop fails later."""
    from langchain.agents import create_agent
    from langchain.tools import tool
    from langchain_groq import ChatGroq
    from langgraph.checkpoint.memory import InMemorySaver

    eid, cust, order = event["id"], ctx["customer"], ctx["order"]

    @tool
    def issue_refund(amount: float, reason: str) -> dict:
        """Refund the customer to their original payment method."""
        r = tools.issue_refund(eid, cust, amount, reason); results.append(r); return r

    @tool
    def send_replacement(reason: str) -> dict:
        """Ship a free express replacement of the order item."""
        r = tools.send_replacement(eid, cust, order, reason); results.append(r); return r

    promised = sorted(_promise_amounts(ctx))   # credits an agent already promised: paying them is not goodwill

    @tool
    def apply_credit(amount: float, reason: str) -> dict:
        """Add store credit to the customer's account. Goodwill credits are capped per policy; if the result
        status is 'capped', do not give the credit: escalate instead."""
        if float(amount) in promised:
            promised.remove(float(amount))
            r = tools.apply_credit(eid, cust, amount, reason, goodwill=None)
        else:
            r = tools.apply_credit(eid, cust, amount, reason,
                                         goodwill={"episodes": ctx.get("episodes", []), "scope": goodwill_scope(policies)})
        if r["status"] == "capped":
            ctx.setdefault("blocked_tools", []).append(r)   # not an action; run() notes it and routes to a human
        else:
            results.append(r)
        return r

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
            f"Past recoveries on this account (episodic memory): {[e['summary'] for e in ctx.get('episodes', [])]}\n"
            f"Open promises: {ctx['open_promises']}\nPast call/chat/email transcripts: {[h.get('transcript') for h in ctx['history']]}\nSignals: {s}\nPolicy: {policies}\n"
            f"Message ({event['trigger']}): {event['text']}")
    out = agent.invoke({"messages": [{"role": "user", "content": user}]},
                       {"configurable": {"thread_id": f"case-{eid}"}})
    content = out["messages"][-1].content
    try:  # v2 prompt asks for structured JSON; show only the customer-facing reply
        import json as _json
        m = re.search(r"\{.*\}", content, re.S)
        content = _json.loads(m.group(0)).get("reply") or content if m else content
    except (ValueError, AttributeError):
        pass
    return results, content


def pick_lane(results, blocked):
    if blocked or any(r["status"] == "pending_approval" for r in results):
        return "needs_human"
    if any(r["kind"] in ("case", "callback") for r in results):
        return "actions_created"
    return "auto_resolved"


@config.traceable(name="kintsugi_case")
def run(event_id, prompt_version="v2", use_memory=True, use_account_policy=True):
    """One autonomous run for one case. Ablations: `use_memory=False` switches episodic memory off,
    `use_account_policy=False` hides the business-account policy from retrieval (as if it were not written down)."""
    event = db.get_event(event_id)
    wm = memory.WorkingMemory(event)          # short-term memory: starts empty for every case
    wm.note("Trigger", f"{event['trigger']} from {event['customer_id']} on {event['order_id'] or 'account'}"
            + (f", score {event['score']}/5" if event["score"] else ""), data={"text": event["text"]})

    guard = check_input(event["text"])
    wm.note("Input guardrail", f"flags={guard['flags'] or 'none'}; blocked={guard['blocked']}",
            why="prompt injection pattern found" if guard["blocked"] else None)

    ctx = wm.remember("context", build_context(event))
    c = ctx["customer"]
    if prompt_version != "rules":
        ctx["transcript_promises"] = promises_in_transcripts(ctx)
    wm.note("Lookup customer data", f"{c['name']} | {c['tier']} | ${c['lifetime_spend']:,.0f} spend | "
                                    f"{ctx['repeat_contacts']} prior contacts | {len(ctx['open_promises'])} open promises")
    if ctx.get("transcript_promises"):
        wm.note("Read transcripts", "; ".join(p["promise"] for p in ctx["transcript_promises"]),
                why="free text: an agent promised this on a call/chat/email; no structured record exists")

    account = db.account_of(c["id"])
    episodes = memory.recent_episodes(account) if use_memory else []
    ctx["episodes"] = wm.remember("episodes", episodes)
    ep_tokens = sum(memory.approx_tokens(e["summary"]) for e in episodes)
    wm.note("Read episodic memory",
            (f"account {account}: {len(episodes)} one-line episode(s) across its profiles, ~{ep_tokens} tokens; "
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

    results, s, policies = [], {}, []
    try:
        s = wm.remember("signals", sig.extract(guard["text"], event.get("score")))
        wm.note("Signals", f"{s['sentiment']} ({s['strength']}/5), causes={s['root_causes']}, wants={s['wants']}, "
                           f"urgency={s['urgency']}, churn={s['churn_risk']}")

        query = f"{' '.join(s['root_causes'])} {' '.join(s['wants'])} {guard['text']}".replace("_", " ")
        policies = retrieval.search_policy(query, k=3)
        source = f"source: {retrieval.LAST_SOURCE['source']}" + (f" ({retrieval.LAST_SOURCE['error'][:80]})"
                                                               if retrieval.LAST_SOURCE["error"] else "")
        if db.profile_count(account) > 1:   # business account with several people: also fetch its account rules
            extra = [p for p in retrieval.search_policy("goodwill credit business account profile", k=1)
                     if p["title"] not in {q["title"] for q in policies}]
            policies += extra
        if not use_account_policy:
            policies = [p for p in policies if p["title"] != ACCOUNT_POLICY]
        policies = wm.remember("policies", policies)
        wm.note("Retrieve policy (RAG)", ", ".join(f"{p['title']} ({p['score']})" for p in policies) or "none",
                why=source + (f"; account {account} has {db.profile_count(account)} profiles, so its account rules "
                              "were retrieved too" if db.profile_count(account) > 1 and use_account_policy else ""))

        if prompt_version == "rules":
            wm.note("Rules engine", "structured fields only; free text (transcripts, survey wording) is not read")
            results, reply = _rules_engine(event, ctx, wm)
        elif config.is_live():
            _, reply = _live_agent(event, ctx, s, policies, prompt_version, results)
            wm.note("Live agent", f"LLM chose {len(results)} tool call(s)")
            for b in ctx.get("blocked_tools", []):
                wm.note("Guardrail: goodwill cap", f"apply_credit ${b['amount']:g} refused",
                        why=f"{b['given']} goodwill credit(s) already for this {b['scope']} in "
                            f"{memory.GOODWILL_WINDOW_DAYS} days (cap {b['cap']}); routed to a human")
        else:  # only when launched with mock
            results, reply = _plan_and_act(event, ctx, s, policies, prompt_version, wm, episodes)
    except Exception as e:
        # Live failure: no fallback to mock. Keep any actions that already ran, send no reply,
        # and hand the case to a human with the error in the trace.
        err = f"{type(e).__name__}: {str(e)[:300]}"
        for r in results:
            wm.note("Tool: " + r["kind"], r["status"], why="ran before the failure")
        wm.note("FAILED", err, why="live mode never falls back to mock; a human must review this case")
        result = {"signals": s or {"sentiment": "unknown", "root_causes": ["error"], "wants": ["unknown"],
                                   "urgency": "medium", "churn_risk": "unknown", "strength": 0},
                  "policies": policies, "actions": results, "reply": None, "lane": "needs_human",
                  "error": err, "guard_in": guard, "guard_out": None, "context": _ctx_brief(ctx),
                  "mode": config.mode_label(), "prompt_version": prompt_version}
        return _close(event, wm, result, write_episode=False)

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
              "lane": pick_lane(results, bool(ctx.get("blocked_tools"))), "guard_in": guard, "guard_out": guard_out,
              "context": _ctx_brief(ctx), "mode": config.mode_label(), "prompt_version": prompt_version}
    return _close(event, wm, result, write_episode=use_memory)


def _close(event, wm, result, write_episode=True):
    """End of run: lane decided, short-term memory saved as the decision trace, episode written."""
    wm.note("Lane", result["lane"])
    if write_episode:
        hist = result["context"].get("history") or []
        same = [h for h in hist if h.get("order_id") == event.get("order_id")] or hist
        channel = same[0]["channel"] if same else None
        eid = memory.write_episode(event, result, channel, who=result["context"]["customer"]["name"].split()[0])
        if eid:
            line = db.q("SELECT summary FROM episodes WHERE id=?", (eid,))[0]["summary"]
            wm.note("Write episodic memory", f"episode #{eid}: {line}",
                    why=f"one line (~{memory.approx_tokens(line)} tokens) instead of the full trace")
        else:
            wm.note("Write episodic memory", "skipped", why="routine feedback, nothing worth remembering")
    result["trace"] = wm.as_pairs()
    result["trace_id"] = memory.trace_id(event["id"])
    wm.save(result["lane"], result["mode"], result.get("prompt_version", "-"))
    db.finish_event(event["id"], result["lane"], result)
    return result


def _promise_amounts(ctx):
    return {_amount(p["promise"]) for p in ctx["open_promises"] + ctx.get("transcript_promises", [])
            if "$" in p["promise"]}


def _ctx_brief(ctx):
    return {"customer": ctx["customer"], "order": ctx["order"], "repeat_contacts": ctx["repeat_contacts"],
            "open_promises": ctx["open_promises"],
            "history": [{k: h[k] for k in ("channel", "order_id", "summary", "created_at")} for h in ctx["history"]],
            "episodes": ctx.get("episodes", [])}


def process_new(prompt_version="v2", use_memory=True, use_account_policy=True):
    return [run(e["id"], prompt_version, use_memory, use_account_policy) for e in reversed(db.get_events("new"))]


def run_story(prompt_version="v2", use_memory=True, use_account_policy=True):
    """The ordered memory story from docs/memory.md: Marcus (case 1) then Sara (case 2), same account."""
    return [run(db.add_event(*ev[:3], ev[4], ev[3]), prompt_version, use_memory, use_account_policy) for ev in db.STORY]
