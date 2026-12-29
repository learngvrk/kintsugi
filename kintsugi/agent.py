"""Kintsugi: one run per case, a fixed pipeline (docs/architecture.md).

guard input (redact, note injection) -> read context -> read episodic memory -> D0 thank-you fast path (score 4-5,
no text) -> read transcripts -> signals (LLM, checked) -> policy (RAG) -> decision table acts (code) -> ONE
structured LLM answer, caution only (judge) -> output guardrail -> tickets, email, lane, trace, episode.

Memory (see docs/memory.md):
- short-term: a WorkingMemory scratchpad for this one run (this one case). Every step is noted with its reason.
- decision trace: the scratchpad, saved when the run ends, for human review and evals.
- long-term / episodic: one episode per finished case; the next case for the same customer reads it.

mock mode uses offline stand-ins for the two LLM calls so the demo and the tests work without keys.
`prompt_version="rules"` is the rules-only baseline used by the evals.
"""
from . import clock, customer_requests, database as db, emails, issues, memory, promises as pr, per_order, retrieval, signals as sig, tools, transcripts, workflow
import json
import re

from .guardrails import check_input, redact
from .facts import build_facts
from .workflow import ACCOUNT_POLICY
from .llm import model_id
from .prompts import prompt_hash

from .policy import POLICY
from .settings import SETTINGS
from .tracing import traceable


def build_context(event):
    customer = db.get_customer(event["customer_id"])
    order = db.get_order(event["order_id"]) if event.get("order_id") else None
    history = db.get_interactions(customer["id"])
    same_issue = [h for h in history if order and h["order_id"] == order["id"]]
    return {"customer": customer, "order": order, "all_orders": db.orders_of(customer["id"]), "order_facts": tools.get_order_details(order), "history": history,
            "duplicate_charges": db.open_duplicate_charges(order["id"]) if order else [],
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
    ctx["found_promises"], ctx["recorded_promises"] = found, recorded      # for the other orders (per_order)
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


def _live_judge(event, ctx, s, policies, plan):  # pragma: no cover - needs keys
    """Stage 6, live: ONE LLM call after the table has acted. The answer is a small JSON form (prompts.JUDGE_PROMPT)
    that code checks (workflow.check_judgment) and applies with caution only (workflow.apply_judgment)."""
    from .llm import chat
    from .prompts import judge_prompt
    eid, cust, order = event["id"], ctx["customer"], ctx["order"]
    done = [f"{a['kind']}" + (f" ${a['amount']:g}" if a.get("amount") else "") + f" ({a['status']})" for a in plan.actions]
    user = (f"Customer: {cust['name']} ({cust['tier']})\nOrder: {order}\nOrder facts: {ctx.get('order_facts')}\n"
            f"Past interactions (channel, date, transcript):\n" + "\n".join(
                f"- {h['channel']}, {h['created_at'][:10]}:\n{redact(h.get('transcript') or h['summary'])[0]}"
                for h in ctx['history']) +
            f"\nSignals: {s}\nPolicy: {policies}\n"
            f"Decision table rows matched: {plan.rows}\nActions already taken in code: {done or 'none'}\n"
            + (f"Problems by order (checked by code): {issues.line(ctx.get('issues') or [], ctx.get('requests') or [])}\n"
               if plan.parts else "") +
            f"Customer requests (checked by code): "
            f"{[(r['kind'], r['order_id'] or 'no order', r['quote'], r['state']) for r in plan.notes.get('requests') or []] or 'none'}\n"
            f"Message ({_trigger_label(event)}): {redact(event['text'])[0]}")
    raw = chat().invoke([{"role": "system", "content": judge_prompt()}, {"role": "user", "content": user}]).text
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        raise ValueError("judge: the LLM answer has no JSON object")
    return workflow.check_judgment(json.loads(m.group(0)))


def _pending_why(r):
    """Why an action waits for staff, in the trace: above the tier limit, or (agent proposals) nothing in the
    records proves it. Never guess the first when it is the second."""
    if r["status"] != "pending_approval" or not r.get("amount"):
        return None
    if r.get("held_by"):
        return f"waiting for staff: {r['hold_reason']}"
    if r.get("after_window"):
        return f"waiting for staff: {r['after_window']}"
    if r.get("staff_reason"):
        return f"waiting for staff: {r['staff_reason']}"
    limit = r.get("tier_limit")
    if limit is not None and float(r["amount"]) + float(r.get("earlier") or 0) > float(limit):
        return ("above tier limit, waiting for staff" if not r.get("earlier") else
                f"the total for this message is above the tier limit (${r['earlier']:g} already paid), waiting for staff")
    return "within the tier limit, but nothing in the records proves it: waiting for staff"


def _main_problem(signals, order, plan):
    """For the offline personal sentence: the first order with a problem, when the message is about several."""
    part = next((p for p in plan.parts if p["causes"] != ["none"]), None)
    return ({**signals, "root_causes": part["causes"]}, part["order"]) if part else (signals, order)


def _trigger_label(event):
    """'survey, post-delivery' / 'survey, post-interaction' / 'email'."""
    st = event.get("survey_type")
    return event["trigger"] + (f", {st.replace('_', '-')}" if st else "")


@traceable(name="kintsugi_case")
def run(event_id, prompt_version="v2", use_memory=True, use_account_policy=True):
    """One autonomous run for one case. Ablations: `use_memory=False` switches episodic memory off,
    `use_account_policy=False` turns the business-account rule off (the cap then counts per account) and hides that
    policy from retrieval.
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
    wm.note("Input guardrail", f"flags={guard['flags'] or 'none'}; redacted, nothing blocked",
            why=("possible prompt injection: the case still runs, because the LLM can't move money and the "
                 "customer's amount is never used" if "prompt_injection" in guard["flags"] else None))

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

    ctx["input_flags"] = guard["flags"]
    ctx["business_account"] = db.profile_count(account) > 1 and use_account_policy
    ctx["versions"] = wm.remember("versions", {"prompts": prompt_hash(), "model": model_id(),
                                               "policy": POLICY.sha, "table": workflow.table_sha()})
    wm.note("Versions", ", ".join(f"{k} {v}" for k, v in ctx["versions"].items()),
            why="two runs with the same versions used the same prompts, model and rules")

    # D0, rules in front: a survey score of 4 or 5 with no text gets the thank-you email; no LLM call, no table.
    if event["trigger"] == "survey" and (event["score"] or 0) >= 4 and not (event["text"] or "").strip():
        plan = workflow.Plan()
        plan.match("D0")
        wm.note("Decide (D0): thank-you, no LLM", f"score {event['score']}/5, no comment",
                why="rules in front: an easy reply never reaches the LLM")
        result = {"signals": {"sentiment": "positive", "strength": event["score"], "root_causes": ["none"],
                              "wants": ["nothing"], "urgency": "low", "churn_risk": "low"},
                  "policies": [], "guard_in": guard, "guard_out": None, "context": _ctx_brief(ctx),
                  "mode": SETTINGS.mode_label(), "prompt_version": prompt_version}
        return _close(event, wm, result, plan, ctx, write_episode=use_memory)

    plan, s, policies, personal = workflow.Plan(), {}, [], ""
    result_judge = None
    try:
        read_history(ctx, wm, with_transcripts=prompt_version != "rules")
        s = wm.remember("signals", sig.extract(guard["text"], event.get("score"), clock.today(),
                                                orders=ctx["all_orders"], order_id=event.get("order_id")))
        raw, raw_wants = list(s["root_causes"]), list(s.get("wants") or [])
        s["root_causes"] = workflow.normalize_causes(raw)
        s["wants"] = workflow.normalize_wants(raw_wants)
        mapped = [f"{a} -> {b}" for a, b in ((raw, s["root_causes"]), (raw_wants, s["wants"])) if a != b]
        wm.note("Signals", f"{s['sentiment']} ({s['strength']}/5), causes={s['root_causes']}, wants={s['wants']}, "
                           f"urgency={s['urgency']}, churn={s['churn_risk']}, topics={s.get('topics') or []}, "
                           f"risks={[r['topic'] for r in s.get('risks') or []] or ['none']}"
                           + (f", customer's date {s['deadline']} (from \"{s.get('deadline_phrase')}\", resolved in code)"
                              if s.get("deadline") else ""),
                why=("mapped to the fixed lists: " + "; ".join(mapped)) if mapped else None)
        # The request list: held from here to the close. The table and the agent act; code checks it at the end.
        ctx["requests"] = customer_requests.from_first_read(s.get("requests"), guard["text"], s["wants"],
                                                            ctx["all_orders"], event.get("order_id"))
        wm.note("Customer requests", "; ".join(f"{r['id']} {r['kind']}" + (f" on {r['order_id']}" if r["order_id"] else "")
                                               + f": \"{r['quote'][:80]}\"" for r in ctx["requests"])
                or "none", why="listed from the message; each one needs an answer before the case can close")
        # The issue list (docs/design/issues.md): which problem and request belong to which order.
        ctx["issues"], lost = issues.build(s.get("issues"), ctx["requests"], guard["text"], ctx["all_orders"],
                                           clock.today(), bool(event.get("photo")), ctx["promises"])
        wm.note("Issues", issues.line(ctx["issues"], ctx["requests"]),
                why="each problem and request on its own order; the order rules run once for each order"
                    + (f"; dropped: {'; '.join(d['cause'] + ', ' + d['why'] for d in lost)}" if lost else ""),
                data=ctx["issues"])
        s["wants"] = per_order.active_wants(s["wants"], ctx["requests"])
        ctx["parts"] = per_order.split(ctx["issues"], ctx["requests"], event.get("order_id"))
        if ctx["parts"]:       # each order has its own causes; the flat list only sums them up
            s["root_causes"], overridden = per_order.all_causes(s["root_causes"], ctx["issues"]), None
        else:
            s["root_causes"], overridden = workflow.reconcile_with_order(s["root_causes"], ctx.get("order_facts"))
            s["root_causes"] = per_order.without_withdrawn(s["root_causes"], event.get("order_id"), ctx["requests"])
        if overridden:
            wm.note("Order record overrides label", f"causes={s['root_causes']}", why=overridden)
        if (s["churn_risk"] == "high" and set(s["root_causes"]) <= {"none", "other"}
                and customer_requests.only_other(ctx["requests"])):
            # "Close my account and delete my data" is a request, not a complaint: staff do it. No call to win them back.
            s["churn_risk"] = "medium"
            wm.note("Churn risk set to medium", "no win-back call", why="the message names no problem, only a request "
                    "that staff must do")
        ctx["facts"] = wm.remember("facts", build_facts(event, ctx, s, clock.today()))
        # Risks (the closed question): only those with the customer's own words, written down before the table acts
        # so every money tool applies them.
        risks, unquoted = workflow.ground_risks(s.get("risks"), [guard["text"]] + [
            redact(h.get("transcript") or h.get("summary"))[0] for h in ctx.get("history", [])], text=guard["text"])
        s["risks_kept"] = risks
        if unquoted:
            wm.note("Risks dropped", ", ".join(r["topic"] for r in unquoted),
                    why="; ".join(f"{r['topic']}: {r['why']}" for r in unquoted))
        workflow.place_holds(event, ctx, risks, wm)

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
        else:  # the decision table acts; then ONE structured LLM answer may only add caution
            plan = workflow.decide_and_act(event, ctx, s, policies, wm, episodes)
            workflow.apply_risks(event, ctx, plan, risks, wm)
            plan.notes.setdefault("requests", ctx["requests"])
            customer_requests.close_check(event, c, plan, wm, "prompt_injection" in guard["flags"])
            try:
                j = (_live_judge(event, ctx, s, policies, plan) if SETTINGS.live
                     else workflow.mock_judgment(*_main_problem(s, ctx["order"], plan), redact(event["text"])[0]))
            except Exception as je:   # the table already acted: keep its actions and email, add caution
                j = {**workflow.JUDGE_DEFAULT, "human_review": True,
                     "reason": f"judge answer unusable ({type(je).__name__}); a person reviews the case"}
            j = workflow.ground_judgment(j, [redact(event["text"])[0]] + [
                redact(h.get("transcript") or h.get("summary"))[0] for h in ctx.get("history", [])])
            result_judge = j
            wm.note("Judge (one structured answer)", f"priority={j['priority']}, callback={j['callback']}, "
                                                      f"human_review={j['human_review']}"
                                                      + {True: f"; evidence found: \"{j['evidence'][:80]}\"",
                                                         False: "; flags dropped (no evidence)", None: ""}[j["grounded"]],
                    why=j["reason"] or "caution only: it can raise priority, add a callback or send to a human")
            personal = workflow.apply_judgment(event, ctx, plan, j, wm)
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
                why=_pending_why(r))

    personal, guard_out = emails.check_personal(personal)
    wm.note("Output guardrail (personal line)", "ok" if guard_out["ok"] else "; ".join(guard_out["issues"]),
            why=None if guard_out["ok"] else "the LLM sentence was dropped; the rest of the email comes from the ledger")
    result = {"signals": s, "policies": policies, "guard_in": guard, "guard_out": guard_out, "judge": result_judge,
              "context": _ctx_brief(ctx), "mode": SETTINGS.mode_label(), "prompt_version": prompt_version}
    return _close(event, wm, result, plan, ctx, personal=personal, write_episode=use_memory)


def _close(event, wm, result, plan, ctx, held=False, personal="", write_episode=True):
    """End of run (stages 6-8): tickets routed, one customer email from the template, lane from the ledger,
    short-term memory saved as the decision trace, episode written."""
    result["actions"] = plan.actions
    result["rows"] = plan.rows
    result["requests"] = plan.notes.get("requests") or []
    result["issues"] = ctx.get("issues")        # None when the first read did not run or failed
    result["agent"] = plan.notes.get("agent")   # set only when the agent behind the rules ran
    result["lane"] = workflow.lane(plan, held)
    wm.note("Lane", result["lane"], why="; ".join(plan.human_reasons) or None)
    before = len(db.q("SELECT id FROM cases WHERE event_id=?", (event["id"],)))
    tools.fulfilment_tickets(event["id"], ctx.get("order"), result["signals"].get("root_causes", []),
                             ctx.get("history", []), ctx.get("order_facts"), plan.parts)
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
