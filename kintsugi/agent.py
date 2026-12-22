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
from . import clock, database as db, emails, memory, promises as pr, retrieval, signals as sig, tools, transcripts, workflow
import json
import re

from .guardrails import check_input, redact
from .facts import build_facts
from .workflow import ACCOUNT_POLICY, goodwill_scope

from .policy import POLICY
from .settings import SETTINGS
from .tracing import traceable


def build_context(event):
    customer = db.get_customer(event["customer_id"])
    order = db.get_order(event["order_id"]) if event.get("order_id") else None
    history = db.get_interactions(customer["id"])
    same_issue = [h for h in history if order and h["order_id"] == order["id"]]
    return {"customer": customer, "order": order, "order_facts": tools.get_order_details(order), "history": history,
            "repeat_contacts": len(same_issue), "open_promises": db.get_open_promises(customer["id"])}


def read_history(ctx, wm, with_transcripts=True):
    """Stage 2, free text: read every past chat/call/email for the customer's frustration and the agent's promises.
    Fills ctx['readings'], ctx['transcript_promises'] (promises nobody recorded) and ctx['promises'] (typed: open rows
    of the promises table + transcript promises). The rules-only baseline reads no free text."""
    ctx["promises"] = [pr.from_row(r) for r in ctx["open_promises"]]
    ctx["readings"], ctx["transcript_promises"] = [], []
    if not with_transcripts:
        return
    readings = transcripts.read_all(ctx["history"])
    recorded = {r["promise"] for r in db.q("SELECT promise FROM promises WHERE customer_id=?", (ctx["customer"]["id"],))}
    found = [p for r in readings for p in r.promises]
    ctx["readings"] = readings
    ctx["transcript_promises"] = pr.unrecorded(found, recorded, (ctx.get("order") or {}).get("id"))
    ctx["promises"] += ctx["transcript_promises"]
    for r in readings:
        if r.peak != "none" or r.dropped:
            wm.note(f"Read transcript ({r.label})",
                    f"frustration {' -> '.join(r.arc)} (start, peak, end)" + (f'; peak: "{r.quote}"' if r.quote else ""),
                    why="customer turns only, highest point kept: greetings and goodbyes can't hide the angry middle"
                        + (f"; LLM output dropped by checks: {'; '.join(r.dropped)}" if r.dropped else ""))
    if ctx["transcript_promises"]:
        wm.note("Read transcripts: promises", "; ".join(p.text for p in ctx["transcript_promises"]),
                why="free text: an agent promised this on a call/chat/email; no structured record exists",
                data=[{"promise": p.text, "quote": p.quote} for p in ctx["transcript_promises"]])


def _rules_engine(event, ctx, wm):
    """Rules-only baseline: structured fields only (order status, survey score, promise table, repeat count, tier).
    No reading of free text, so it misses promises made in a call and churn signals in the survey reply."""
    eid, cust, order = event["id"], ctx["customer"], ctx["order"]
    first, tier = cust["name"].split()[0], cust["tier"]
    rule = lambda name, detail, reason: wm.note("Decide (rule): " + name, detail, why=reason)
    results, lines = [], []
    for p in ctx["promises"]:
        if p.kind == pr.CREDIT and p.amount:
            amt = p.amount
            results.append(tools.apply_credit(eid, cust, amt, f"Promise table: {p.text}", goodwill=None))
            rule("promise table", f"credit ${amt:g}", "R1: open row in the promises table")
            lines.append(f"we've applied the ${amt:g} credit we promised")
    if order and "damaged" in order["status"]:
        results.append(tools.send_replacement(eid, cust, order, "status=delivered_damaged"))
        rule("damaged order", "replace", "R2: order status = delivered_damaged")
        lines.append("a replacement is on its way")
    if order and order["status"] == "delivered_late":
        amt = POLICY.goodwill_for(tier)
        r = tools.apply_credit(eid, cust, amt, "status=delivered_late", goodwill={"scope": "account"})
        if r["status"] in ("capped", "refused"):
            rule("late order", "no credit", f"R3 blocked by apply_credit: {r['status']}")
        else:
            results.append(r)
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
    for p in (ctx["promises"] if version == "v2" else []):
        if p.kind == pr.CREDIT and p.amount:
            amt = p.amount
            r = tools.apply_credit(eid, cust, amt, f"Honouring promise: {p.text}", goodwill=None)
            results.append(r)
            why("Decide: keep promise", f"credit ${amt:g}",
                f"promise found in the {p.source} was never kept (not in any structured field)" if p.source
                else f"open promise '{p.text}' was never kept")
            tools.record_promise(cust["id"], p, kept=r["status"] == "executed")
            if r["status"] == "executed":
                lines.append(f"you were promised a ${amt:g} credit and we didn't apply it. That's now on your account")
        elif p.kind == pr.CALLBACK and p.overdue(clock.today()):
            causes.add("broken_promise")
            why("Decide: flag broken promise", "callback promise still open", f"'{p.text}' due {p.due_on}")

    # 2. Fix the root cause.
    if order and ("damaged_item" in causes or "defective_item" in causes):
        if "refund" in wants:
            r = tools.issue_refund(eid, cust, order["amount"], f"{order['item']} {'/'.join(causes)}", order)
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
    promised_total = sum(float(r["amount"]) for r in results
                         if r["kind"] == "credit" and r.get("credit_type") == "promised" and r["status"] != "rejected")
    if order and "late_delivery" in causes and "delayed_shipment" not in causes and (
            "late" in order["status"] or s["sentiment"] == "negative"):
        scope = goodwill_scope(policies) if version == "v2" else "account"
        scope_txt = f"this profile (policy '{ACCOUNT_POLICY}': cap counts per profile)" if scope == "profile" else "this account"
        # Policy: a promised credit counts toward the late-delivery goodwill amount; top up to it, never stack.
        amt = POLICY.goodwill_for(tier) - promised_total if version == "v2" else POLICY.goodwill_for(tier)
        if amt <= 0:
            why("Decide: no extra goodwill", "skip late-delivery credit",
                f"the promised ${promised_total:g} credit already meets the {tier} goodwill amount of ${POLICY.goodwill_for(tier)}")
            amt = None
        r = (tools.apply_credit(eid, cust, amt, "Late delivery goodwill" + (" (top-up)" if promised_total else ""),
                                goodwill={"scope": scope}) if amt else None)
        if r is None:
            pass
        elif r["status"] == "capped":
            goodwill_cap_hit = True
            why("Decide: no more goodwill", "skip late-delivery credit, escalate instead",
                f"apply_credit refused (goodwill cap): the credit ledger shows {r['given']} goodwill credit(s) already "
                f"for {scope_txt} in {POLICY.goodwill_window_days} days (cap {r['cap']})")
            lines.append("this is the second late delivery in a few weeks, and that's not OK. "
                         "I've asked a senior teammate to look at what's going wrong with your deliveries")
        else:
            results.append(r)
            topup = f"top-up from the promised ${promised_total:g} to the {tier} amount of ${POLICY.goodwill_for(tier)}; " if promised_total else ""
            why("Decide: goodwill credit", f"${amt:g}", f"late delivery, {topup}{tier} goodwill; "
                f"{r['given_before']} goodwill credit(s) in the ledger for {scope_txt}, under the cap of {POLICY.goodwill_cap}")
            if r["status"] == "executed":
                lines.append(f"I've added a further ${amt:g} credit for the late delivery" if promised_total
                             else f"I've added a ${amt:g} credit for the late delivery")
            # Account context comes from episodic memory: what happened with OTHER profiles of this account.
            others = memory.goodwill_in_episodes(episodes) - memory.goodwill_in_episodes(episodes, customer_id=cust["id"])
            if scope == "profile" and others > 0:
                acct = db.account_of(cust["id"])
                results.append(tools.create_case(eid, cust, f"Repeated late deliveries on account {acct}",
                                                 f"Late delivery for {cust['name']}; another profile on {acct} already "
                                                 f"received {others} goodwill credit(s) in {POLICY.goodwill_window_days} days. "
                                                 "Check the carrier / depot for this account.", priority="high"))
                why("Decide: flag account pattern", f"case for account {acct}",
                    f"episodic memory: another profile on this account got {others} goodwill credit(s) recently "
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
                                ("goodwill cap reached (credit ledger)", goodwill_cap_hit)] if hit]
    if version == "v2" and reasons:
        summary = (f"{cust['name']} ({tier}, ${cust['lifetime_spend']:,.0f} lifetime). "
                   f"{ctx['repeat_contacts']} prior contacts on {order['id'] if order else 'account'}. "
                   f"Causes: {', '.join(sorted(causes))}. Churn risk {s['churn_risk']}. Wants: {', '.join(sorted(wants))}.")
        if goodwill_cap_hit:
            summary += " The goodwill cap for this account is reached; needs a root-cause look."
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


def _live_agent_full(event, ctx, s, policies, prompt_version, results):  # pragma: no cover - needs keys
    """v1 baseline only: the LLM gets every tool and decides everything (the design before the workflow spec).
    `results` is filled in as tools run, so the caller still sees executed actions if the loop fails later."""
    from langchain.agents import create_agent
    from langchain.tools import tool
    from langchain_groq import ChatGroq
    from langgraph.checkpoint.memory import InMemorySaver

    eid, cust, order = event["id"], ctx["customer"], ctx["order"]

    @tool
    def issue_refund(amount: float, reason: str) -> dict:
        """Refund the customer to their original payment method."""
        r = tools.issue_refund(eid, cust, amount, reason, order); results.append(r); return r

    @tool
    def send_replacement(reason: str) -> dict:
        """Ship a free express replacement of the order item."""
        r = tools.send_replacement(eid, cust, order, reason); results.append(r); return r

    # Credits an agent already promised (open promise rows, or found in a transcript): paying them is not goodwill.
    unpaid = [p for p in ctx["promises"] if p.kind == pr.CREDIT and p.amount]

    @tool
    def apply_credit(amount: float, reason: str) -> dict:
        """Add store credit to the customer's account. Pay any credit an agent already promised FIRST, at its
        promised amount. A late-delivery goodwill credit then only tops up to the tier amount (never stack both).
        If the result status is 'refused', read max_allowed and reason; if it is 'capped', do not give the credit:
        escalate instead."""
        match = next((p for p in unpaid if p.amount == float(amount)), None)
        if match:
            unpaid.remove(match)
            r = tools.apply_credit(eid, cust, amount, reason, goodwill=None)
            tools.record_promise(cust["id"], match, kept=r["status"] == "executed")
        elif unpaid:
            r = {"kind": "credit", "amount": amount, "status": "refused",
                 "reason": "pay the promised credit first: " + "; ".join(p.text for p in unpaid)}
        else:
            r = tools.apply_credit(eid, cust, amount, reason, goodwill={"scope": goodwill_scope(policies)})
        if r["status"] == "capped":
            ctx.setdefault("blocked_tools", []).append(r)   # not an action; run() notes it and routes to a human
        elif r["status"] == "refused":
            ctx.setdefault("refused_tools", []).append(r)   # the model is told why and may call again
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
        model=ChatGroq(model=SETTINGS.groq_model, api_key=SETTINGS.groq_api_key, temperature=0),
        tools=[issue_refund, send_replacement, apply_credit, create_case, escalate, schedule_callback],
        system_prompt=__import__("kintsugi.prompts", fromlist=["PROMPTS"]).PROMPTS[prompt_version],
        checkpointer=InMemorySaver(),
    )
    user = (f"Customer: {cust['name']} ({cust['tier']}, ${cust['lifetime_spend']:,.0f} lifetime)\nOrder: {order}\nRepeat contacts: {ctx['repeat_contacts']}\n"
            f"Past recoveries on this account (episodic memory): {[e['summary'] for e in ctx.get('episodes', [])]}\n"
            f"Open promises: {ctx['open_promises']}\n"
            f"Past interactions (channel, date, transcript):\n" + "\n".join(
                f"- {h['channel']}, {h['created_at'][:10]}:\n{redact(h.get('transcript') or h['summary'])[0]}"
                for h in ctx['history']) +
            f"\nSignals: {s}\nPolicy: {policies}\n"
            f"Message ({_trigger_label(event)}): {redact(event['text'])[0]}")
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


def _live_maydo(event, ctx, s, policies, plan, prompt_version):  # pragma: no cover - needs keys
    """v2 live: the must-do actions already ran in code (workflow.decide_and_act). The LLM sees what was done,
    may add may-do actions (a follow-up case; an express re-ship when a delayed parcel will miss the customer's
    date), and writes ONE personal sentence for the email. Returns that sentence."""
    from langchain.agents import create_agent
    from langchain.tools import tool
    from langchain_groq import ChatGroq
    from langgraph.checkpoint.memory import InMemorySaver
    from .prompts import PROMPTS

    eid, cust, order = event["id"], ctx["customer"], ctx["order"]

    @tool
    def create_case(title: str, summary: str, priority: str = "normal") -> dict:
        """Open an extra follow-up case for the team, only for something the actions already taken don't cover."""
        repeat = workflow.repeats_done_action(f"{title} {summary}", plan.actions)
        if repeat:
            r = {"kind": "case", "status": "refused", "reason": f"already done in code: {repeat}. Don't open a case for it."}
            plan.refused.append({"title": title, **r})
            return r
        r = tools.create_case(eid, cust, title, summary, priority); plan.add(r); plan.match("may-do"); return r

    may_do = [create_case]
    if order and "delayed_shipment" in s["root_causes"] and not any(a["kind"] == "replace" for a in plan.actions):
        @tool
        def express_reship(reason: str) -> dict:
            """Ship a free express replacement now, only if the delayed parcel will miss a date the customer named."""
            r = tools.send_replacement(eid, cust, order, f"express re-ship: {reason}"); plan.add(r)
            plan.match("may-do"); return r
        may_do.append(express_reship)

    agent = create_agent(
        model=ChatGroq(model=SETTINGS.groq_model, api_key=SETTINGS.groq_api_key, temperature=0),
        tools=may_do, system_prompt=PROMPTS[prompt_version], checkpointer=InMemorySaver())
    done = [f"{a['kind']}" + (f" ${a['amount']:g}" if a.get("amount") else "") + f" ({a['status']})" for a in plan.actions]
    user = (f"Customer: {cust['name']} ({cust['tier']})\nOrder: {order}\nOrder facts: {ctx.get('order_facts')}\n"
            f"Past interactions (channel, date, transcript):\n" + "\n".join(
                f"- {h['channel']}, {h['created_at'][:10]}:\n{redact(h.get('transcript') or h['summary'])[0]}"
                for h in ctx['history']) +
            f"\nSignals: {s}\nPolicy: {policies}\n"
            f"Decision table rows matched: {plan.rows}\nActions already taken in code: {done or 'none'}\n"
            f"Message ({_trigger_label(event)}): {redact(event['text'])[0]}")
    out = agent.invoke({"messages": [{"role": "user", "content": user}]},
                       {"configurable": {"thread_id": f"case-{eid}"}})
    return out["messages"][-1].content


def _trigger_label(event):
    """'survey, post-delivery' / 'survey, post-interaction' / 'email'."""
    st = event.get("survey_type")
    return event["trigger"] + (f", {st.replace('_', '-')}" if st else "")


@traceable(name="kintsugi_case")
def run(event_id, prompt_version="v2", use_memory=True, use_account_policy=True):
    """One autonomous run for one case. Ablations: `use_memory=False` switches episodic memory off,
    `use_account_policy=False` hides the business-account policy from retrieval (as if it were not written down).
    Each event runs once: a second call (double click, second worker, webhook retry) returns the stored result and
    takes no action."""
    if not db.claim_event(event_id):
        done = db.get_event(event_id)
        if done and done.get("result_json"):
            return json.loads(done["result_json"])
        raise RuntimeError(f"event {event_id} is already being processed")
    event = db.get_event(event_id)
    wm = memory.WorkingMemory(event)          # short-term memory: starts empty for every case
    wm.note("Trigger", f"{_trigger_label(event)} from {event['customer_id']} on {event['order_id'] or 'account'}"
            + (f", score {event['score']}/5" if event["score"] else ""), data={"text": event["text"]})

    guard = check_input(event["text"])
    wm.note("Input guardrail", f"flags={guard['flags'] or 'none'}; blocked={guard['blocked']}",
            why="prompt injection pattern found" if guard["blocked"] else None)

    ctx = wm.remember("context", build_context(event))
    c = ctx["customer"]
    ctx.setdefault("promises", [pr.from_row(r) for r in ctx["open_promises"]])
    wm.note("Lookup customer data", f"{c['name']} | {c['tier']} | ${c['lifetime_spend']:,.0f} spend | "
                                    f"{ctx['repeat_contacts']} prior contacts | {len(ctx['open_promises'])} open promises")
    f = ctx.get("order_facts")
    if f:
        wm.note("Lookup order details",
                f"{f['order_id']} {f['status']} | {f['shipping_method'] or 'shipping n/a'} | promised {f['promised_on']} | "
                + (f"delivered {f['delivered_on']}" if f["delivered"] else f"not delivered ({f['carrier_status']})")
                + ("" if f["days_late"] is None else f" | {f['days_late']} day(s) past the promised date"),
                why="order facts decide which late-delivery rule applies, not the wording of the message")

    account = db.account_of(c["id"])
    episodes = memory.recent_episodes(account) if use_memory else []
    ctx["episodes"] = wm.remember("episodes", episodes)
    ep_tokens = sum(memory.approx_tokens(e["summary"]) for e in episodes)
    wm.note("Read episodic memory",
            (f"account {account}: {len(episodes)} one-line episode(s) across its profiles, ~{ep_tokens} tokens; "
             f"{memory.goodwill_in_episodes(episodes)} goodwill credit(s) mentioned in {POLICY.goodwill_window_days} days"
             if use_memory else "memory OFF (ablation)"),
            data=[e["summary"] for e in episodes] or None)

    if guard["blocked"]:
        plan = workflow.Plan()
        plan.match("D1")
        note = f"Blocked message (possible prompt injection). Flags: {guard['flags']}. Redacted text: {guard['text']}"
        plan.add(tools.escalate(event_id, c, note, ticket=("Review a blocked message and reply",
                                                            f"{note}. Review it and reply to {c['name']}.")))
        plan.human_reasons.append("blocked message")
        wm.note("Decide (D1): hold for staff review", "no tools run", why="input guardrail blocked the message")
        result = {"signals": {"sentiment": "unknown", "root_causes": ["security_flag"], "wants": ["unknown"],
                              "urgency": "medium", "churn_risk": "unknown", "strength": 0},
                  "policies": [], "guard_in": guard, "guard_out": None, "context": _ctx_brief(ctx),
                  "mode": SETTINGS.mode_label(), "prompt_version": prompt_version}
        return _close(event, wm, result, plan, ctx, held=True)

    plan, s, policies, personal = workflow.Plan(), {}, [], ""
    try:
        read_history(ctx, wm, with_transcripts=prompt_version != "rules")
        s = wm.remember("signals", sig.extract(guard["text"], event.get("score")))
        raw, raw_wants = list(s["root_causes"]), list(s.get("wants") or [])
        s["root_causes"] = workflow.normalize_causes(raw)
        s["wants"] = workflow.normalize_wants(raw_wants)
        mapped = [f"{a} -> {b}" for a, b in ((raw, s["root_causes"]), (raw_wants, s["wants"])) if a != b]
        wm.note("Signals", f"{s['sentiment']} ({s['strength']}/5), causes={s['root_causes']}, wants={s['wants']}, "
                           f"urgency={s['urgency']}, churn={s['churn_risk']}",
                why=("mapped to the fixed lists: " + "; ".join(mapped)) if mapped else None)
        s["root_causes"], overridden = workflow.reconcile_with_order(s["root_causes"], ctx.get("order_facts"))
        if overridden:
            wm.note("Order record overrides label", f"causes={s['root_causes']}", why=overridden)
        ctx["facts"] = wm.remember("facts", build_facts(event, ctx, s, clock.today()))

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
            results, _ = _rules_engine(event, ctx, wm)
            plan.actions = results
        elif prompt_version == "v1":   # naive baseline: fixes the item only
            if SETTINGS.live:
                _, personal = _live_agent_full(event, ctx, s, policies, prompt_version, plan.actions)
            else:
                plan.actions, _ = _plan_and_act(event, ctx, s, policies, prompt_version, wm, episodes)
        else:  # v2: the decision table runs the must-do actions; live, the LLM may add may-do actions
            plan = workflow.decide_and_act(event, ctx, s, policies, wm, episodes)
            if SETTINGS.live:
                n = len(plan.actions)
                personal = _live_maydo(event, ctx, s, policies, plan, prompt_version)
                wm.note("Live agent (may-do)", f"LLM added {len(plan.actions) - n} action(s)",
                        why="must-do actions already ran in code; the LLM may only add may-do actions")
                for r in plan.refused:
                    wm.note("Guardrail: may-do refused", f"create_case '{r['title']}'", why=r["reason"])
            else:
                personal = emails.mock_personal_line(s, ctx["order"])
    except Exception as e:
        # Live failure: no fallback to mock. Keep any actions that already ran, send only the holding email,
        # and hand the case to a human with the error in the trace.
        err = f"{type(e).__name__}: {str(e)[:300]}"
        for r in plan.actions:
            wm.note("Tool: " + r["kind"], r["status"], why="ran before the failure")
        wm.note("FAILED", err, why="live mode never falls back to mock; a human must review this case")
        plan.human_reasons.append("run failed")
        result = {"signals": s or {"sentiment": "unknown", "root_causes": ["error"], "wants": ["unknown"],
                                   "urgency": "medium", "churn_risk": "unknown", "strength": 0},
                  "policies": policies, "error": err, "guard_in": guard, "guard_out": None,
                  "context": _ctx_brief(ctx), "mode": SETTINGS.mode_label(), "prompt_version": prompt_version}
        return _close(event, wm, result, plan, ctx, held=True, write_episode=False)

    for r in plan.actions:
        wm.note("Tool: " + r["kind"], f"{r['status']}" + (f" ${r['amount']:g} (limit ${r['tier_limit']})"
                                                           if r.get("amount") else ""),
                why="above tier limit, waiting for staff" if r["status"] == "pending_approval" and r.get("amount") else None)

    personal, guard_out = emails.check_personal(personal)
    wm.note("Output guardrail (personal line)", "ok" if guard_out["ok"] else "; ".join(guard_out["issues"]),
            why=None if guard_out["ok"] else "the LLM sentence was dropped; the rest of the email comes from the ledger")
    result = {"signals": s, "policies": policies, "guard_in": guard, "guard_out": guard_out,
              "context": _ctx_brief(ctx), "mode": SETTINGS.mode_label(), "prompt_version": prompt_version}
    return _close(event, wm, result, plan, ctx, personal=personal, write_episode=use_memory)


def _close(event, wm, result, plan, ctx, held=False, personal="", write_episode=True):
    """End of run (stages 6-8): tickets routed, one customer email from the template, lane from the ledger,
    short-term memory saved as the decision trace, episode written."""
    result["actions"] = plan.actions
    result["rows"] = plan.rows
    result["lane"] = workflow.lane(plan, held)
    wm.note("Lane", result["lane"], why="; ".join(plan.human_reasons) or None)
    before = len(db.q("SELECT id FROM cases WHERE event_id=?", (event["id"],)))
    tools.fulfilment_tickets(event["id"], ctx.get("order"), result["signals"].get("root_causes", []),
                             ctx.get("history", []), ctx.get("order_facts"))
    rows = db.q("SELECT team, title, source FROM cases WHERE event_id=? ORDER BY id", (event["id"],))
    tickets = [t for t in rows if t["source"] != "fulfilment"]
    sent = [t for t in rows if t["source"] == "fulfilment"]
    if tickets:
        wm.note("Tickets", "; ".join(f"{t['team']}: {t['title']}" for t in tickets),
                why=f"work a person must do: {before} from the decision table or an escalation, "
                    f"{len(tickets) - before} from routing rules")
    if sent:
        wm.note("Fulfilment", "; ".join(f"{t['team']}: {t['title']}" for t in sent),
                why="system requests for actions already taken; no person needs to decide")
    kind, subject, body = emails.build(event, ctx["customer"], ctx.get("order"), plan, held, result["signals"], personal)
    mid = db.queue_email(event["id"], event["customer_id"], kind, subject, body)
    result["email"] = {"id": mid, "kind": kind, "subject": subject}
    result["reply"] = body
    wm.note("Email queued", f"{kind}: {subject}", why=f"template '{kind}' filled from the actions ledger")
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
    return {p.amount for p in ctx.get("promises", []) if p.amount}


def _ctx_brief(ctx):
    return {"customer": ctx["customer"], "order": ctx["order"], "order_facts": ctx.get("order_facts"),
            "repeat_contacts": ctx["repeat_contacts"],
            "open_promises": ctx["open_promises"],
            "history": [{k: h[k] for k in ("channel", "order_id", "summary", "created_at")} for h in ctx["history"]],
            "episodes": ctx.get("episodes", []),
            "transcript_promises": [p.as_dict() for p in ctx.get("transcript_promises", [])],
            "readings": [r.as_dict() for r in ctx.get("readings", [])],
            "facts": ctx["facts"].as_dict() if ctx.get("facts") else None}


def process_new(prompt_version="v2", use_memory=True, use_account_policy=True):
    return [run(e["id"], prompt_version, use_memory, use_account_policy) for e in reversed(db.get_events("new"))]


def run_story(prompt_version="v2", use_memory=True, use_account_policy=True):
    """The ordered memory story from docs/memory.md: Marcus (case 1) then Sara (case 2), same account."""
    return [run(db.add_event(*ev[:3], ev[4], ev[3]), prompt_version, use_memory, use_account_policy) for ev in db.STORY]
