"""Stages 3 to 5 and 8 of the workflow spec (docs/workflow.md): map signals to the fixed lists, run the
decision table, pick the lane.

The decision table itself is data: rules/decision_table.yaml, walked by kintsugi/rules.py, with one small
handler per action in kintsugi/handlers.py. Several rows can match one case (Marcus: D2 + D3 + D6); their
must-do actions all run. The LLM (live mode) only reads the messy text before this (signals) and may add
may-do actions after it. Mock and live share this code (decision 7 of the spec).
"""
import re

from . import clock, customer_requests, rules, tools
from .facts import build_facts
from .policy import POLICY
from .guardrails import redact
from .handlers import ACCOUNT_POLICY, Plan, Run, _short, goodwill_scope

__all__ = ["ACCOUNT_POLICY", "Plan", "goodwill_scope", "normalize_causes", "normalize_wants", "reconcile_with_order",
           "decide_and_act", "repeats_done_action", "lane"]

# Stage 3 contract: root causes come from this fixed list. Anything else the LLM writes is mapped, or becomes other.
ROOT_CAUSES = ("late_delivery", "delayed_shipment", "damaged_item", "defective_item", "broken_promise", "none", "other")
_CAUSE_WORDS = [
    ("broken_promise", ("promise", "never got", "not applied", "no one called", "nobody called", "callback")),
    ("delayed_shipment", ("not arrived", "not here", "still not", "in transit", "where is", "tracking", "delayed shipment",
                          "not delivered", "stuck")),
    ("late_delivery", ("late", "delay", "slow")),
    ("damaged_item", ("damage", "broken", "shattered", "dent", "crack", "leak")),
    ("defective_item", ("defect", "faulty", "crackl", "not working", "stopped working", "malfunction")),
    ("none", ("none", "no issue", "positive", "praise", "compliment")),
]


def normalize_causes(raw):
    """Map whatever the signals step wrote ('late delivery', 'Late-Delivery', 'shipping delay') onto the fixed list.
    Order matters: 'delayed shipment' is checked before plain 'late'."""
    out = []
    for c in raw or []:
        text = str(c).lower().replace("-", " ").replace("_", " ")
        key = text.replace(" ", "_")
        if key in ROOT_CAUSES:
            hit = key
        else:
            hit = next((name for name, words in _CAUSE_WORDS if any(w in text for w in words)), "other")
        if hit not in out:
            out.append(hit)
    return out or ["none"]


# Stage 3 contract for wants: a fixed list too, so "full_refund" or "money back" still means refund.
WANTS = ("refund", "replacement", "credit", "status_update", "acknowledgement", "nothing")
_WANT_WORDS = [("refund", ("refund", "money back", "reimburs")),
               ("replacement", ("replac", "new one", "exchange", "reship", "re-ship")),
               ("credit", ("credit", "compensat", "voucher")),
               ("status_update", ("status", "update", "track", "where", "when", "eta", "arriv", "deliver")),
               ("nothing", ("nothing", "none", "no action"))]


def normalize_wants(raw):
    out = []
    for w in raw or []:
        text = str(w).lower().replace("-", " ").replace("_", " ")
        key = text.replace(" ", "_")
        hit = key if key in WANTS else next((n for n, words in _WANT_WORDS if any(x in text for x in words)),
                                            "acknowledgement")
        if hit not in out:
            out.append(hit)
    return out or ["acknowledgement"]


def reconcile_with_order(causes, facts):
    """The order record beats the LLM's label: an order that has not been delivered is a delayed shipment, one that
    has been delivered is a late delivery. Returns (causes, reason or None)."""
    if not facts:
        return causes, None
    swap = (("late_delivery", "delayed_shipment", "the order record shows it has not been delivered yet")
            if not facts["delivered"] else
            ("delayed_shipment", "late_delivery", f"the order record shows it was delivered on {facts['delivered_on']}"))
    old, new, why = swap
    if old not in causes:
        return causes, None
    out = [c for c in causes if c != old]
    if new not in out:
        out.append(new)
    return out, f"{why}: {old} -> {new}"


def _amount(text, default=10.0):
    m = re.search(r"\$(\d+(?:\.\d+)?)", text)
    return float(m.group(1)) if m else default


def table_sha():
    """Short hash of rules/decision_table.yaml (the table the rows use), for the trace."""
    return rules.load()["sha"]


def decide_and_act(event, ctx, s, policies, wm, episodes):
    """Stage 5: walk the decision table (rules/decision_table.yaml) and run the must-do actions of every row
    that matches. Returns a Plan."""
    facts = ctx.get("facts") or build_facts(event, ctx, s, clock.today())
    return rules.evaluate(Run(event, ctx, s, policies, wm, episodes, facts))


_DONE_WORDS = {"credit": ("credit",), "refund": ("refund",), "replace": ("replacement", "replace", "reship", "re-ship"),
               "escalate": ("escalat", "senior agent", "supervisor"), "callback": ("callback", "call back", "call the customer")}


def repeats_done_action(text, actions):
    """A may-do case may not repeat what code already did (a live run opened 'Missing $10 credit' after the $10
    was paid). Returns the repeated action, or None."""
    low = text.lower()
    for a in actions:
        if a["status"] in ("executed", "pending_approval") and any(w in low for w in _DONE_WORDS.get(a["kind"], ())):
            return _short(a)
    return None


def lane(plan, held=False):
    """Stage 8: the lane comes from the ledger. Needs human = something waits on a person before the customer's
    issue can move. Actions created = a team has follow-up work (case, escalation or callback). Waiting on
    customer = we asked the customer for something (a photo) and no team has work yet. A team's work comes first:
    a customer who is asked for a photo AND gets a supervisor callback must show up where staff look, not under
    "waiting on customer". Routing tickets don't count."""
    if held or plan.human_reasons or any(a["status"] == "pending_approval" for a in plan.actions):
        return "needs_human"
    if any(a["kind"] in ("case", "callback", "escalate") for a in plan.actions):
        return "actions_created"
    if plan.notes.get("need_photo"):
        return "waiting_on_customer"
    return "auto_resolved"


# ---------------------------------------------------------------- stage 6: the LLM's one structured answer
# After the table has acted, the LLM answers a small form (prompts.JUDGE_PROMPT). Code checks it and applies it
# with one rule: the answer may only make the case MORE careful. It can raise case priority, add an escalation
# with a callback, or send the case to a human. It can't cancel or lower anything, and it never touches money.

JUDGE_DEFAULT = {"priority": "normal", "callback": False, "human_review": False, "review_topic": "", "missed_request": "",
                 "reason": "", "evidence": "", "personal_line": ""}
MIN_EVIDENCE_CHARS = 8   # "angry" alone is not evidence; a phrase the customer wrote is


def _as_bool(v):
    if isinstance(v, bool):
        return v
    if str(v).strip().lower() in ("true", "yes", "1"):
        return True
    if str(v).strip().lower() in ("false", "no", "0", "", "none", "null"):
        return False
    raise ValueError(f"judge: {v!r} is not true or false")


def check_judgment(data):
    """Code checks on the LLM's form. A wrong value raises, so the case goes to a human instead of a guess."""
    if not isinstance(data, dict):
        raise ValueError("judge: the answer is not a JSON object")
    pr = str(data.get("priority", "normal")).strip().lower()
    if pr not in ("normal", "high"):
        raise ValueError(f"judge: priority={data.get('priority')!r} is not normal or high")
    return {"priority": pr, "callback": _as_bool(data.get("callback", False)),
            "human_review": _as_bool(data.get("human_review", False)),
            "review_topic": str(data.get("review_topic") or "").strip().lower()[:40],
            "missed_request": str(data.get("missed_request") or "").strip().lower()[:40],
            "reason": str(data.get("reason") or "").strip()[:200],
            "evidence": str(data.get("evidence") or "").strip()[:300],
            "personal_line": str(data.get("personal_line") or "").strip()}


def _norm(text):
    return re.sub(r"[^a-z0-9$]+", " ", (text or "").lower()).strip()


def ground_judgment(j, sources):
    """Every flag must rest on the customer's own words. The LLM quotes them (evidence); code looks for the quote in
    the message and the transcripts it was shown. No quote, or a quote that isn't there: the flags are dropped and
    the case keeps exactly what the table did (failure class from the first live run, 22 Dec 2026: the judge asked
    for a human review because of a 'pending goodwill credit adjustment' that did not exist). Same rule as the
    transcript reader's quotes. The personal sentence is kept; it has its own guardrail."""
    flagged = j["priority"] == "high" or j["callback"] or j["human_review"]
    if not flagged:
        return {**j, "grounded": None}
    ev = _norm(j.get("evidence"))
    found = len(ev) >= MIN_EVIDENCE_CHARS and any(ev in _norm(s) for s in sources if s)
    if found:
        return {**j, "grounded": True}
    return {**JUDGE_DEFAULT, "personal_line": j["personal_line"], "grounded": False,
            "reason": f"flags dropped: evidence {'missing' if not ev else 'not found in the message or history'}"
                      f" (was: {j['reason'] or 'no reason'})"}


def mock_judgment(signals, order, text=""):
    """Offline stand-in: high urgency raises priority, quoting the message's first sentence as evidence; never asks
    for a callback or a human (the table did that)."""
    from .emails import mock_personal_line
    high = signals.get("urgency") == "high"
    first = re.split(r"(?<=[.!?])\s", (text or "").strip())[0] if text else ""
    return {**JUDGE_DEFAULT, "priority": "high" if high else "normal",
            "reason": "high urgency in the message" if high else "", "evidence": first if high else "",
            "personal_line": mock_personal_line(signals, order)}


def nothing_left_open(plan):
    """The case is answered: every customer request has an answer (kintsugi/customer_requests.py; with no request on
    the list, something was done), nothing waits for approval, no money was held or refused, and no rule or risk
    asked for a person. Then a request 'for a person to check' has nothing to decide (failure
    class 7, live 22-23 Dec: proven refunds sent to a person 'to verify the refund went through')."""
    reqs = plan.notes.get("requests")
    answered = customer_requests.all_answered(reqs) if reqs else bool(plan.actions)
    return answered and not plan.human_reasons and not plan.refused and not any(
        a["status"] == "pending_approval" for a in plan.actions)


def confirm_risk(topic, quote, text):
    """The meaning check: do these words really mean this risk, by its definition in rules/risks.yaml? A second,
    short LLM question with the definition, examples and look-alikes, asked only when a risk is raised. Returns
    {"ok", "confidence", "why"}; ok needs "means" and confidence >= confidence_threshold. Offline: the risk's
    mock_words stand in. If the live check itself fails, the risk is kept (money then waits for staff): a missed
    dispute can pay twice, a kept one only asks a person to look."""
    from . import risk_config
    from .settings import SETTINGS
    cfg = risk_config.load()
    rule = cfg.risk(topic)
    if not rule:
        return {"ok": False, "confidence": 0.0, "why": f"{topic} is not in rules/risks.yaml"}
    if not SETTINGS.live:
        means = any(w in (quote or "").lower() for w in rule["mock_words"]) or not rule["mock_words"]
        conf = 0.9
    else:  # pragma: no cover - needs keys
        try:
            means, conf, why = _live_confirm(topic, rule, quote, text)
        except Exception as e:  # noqa: BLE001
            return {"ok": True, "confidence": None, "means": None, "why": f"meaning check failed ({type(e).__name__}); kept"}
        return {"ok": bool(means) and conf >= cfg.threshold_for(topic), "confidence": conf, "means": bool(means),
                "why": f"{'means' if means else 'does not mean'} {topic} ({conf:.2f}, needs {cfg.threshold_for(topic):.2f}): {why}"}
    return {"ok": means and conf >= cfg.threshold_for(topic), "confidence": conf, "means": means,
            "why": f"{'means' if means else 'does not mean'} {topic} (offline stand-in)"}


def _live_confirm(topic, rule, quote, text):  # pragma: no cover - needs keys
    import json
    from .llm import chat
    from .prompts import VERIFY_PROMPT
    raw = chat().invoke(VERIFY_PROMPT.format(
        name=topic, definition=rule["definition"], counts=" | ".join(rule["counts"]) or "-",
        nots=" | ".join(rule["not"]) or "-", text=text, quote=quote)).text
    m = re.search(r"\{.*\}", raw, re.S)
    data = json.loads(m.group(0)) if m else {}
    conf = float(data.get("confidence") or 0)
    return bool(data.get("means")), max(0.0, min(1.0, conf)), str(data.get("why") or "")[:160]


def ground_risks(risks, sources, text=None):
    """Every risk needs the customer's own words, and the words must mean that risk. A quote that isn't in the
    message or the transcripts, or fails the meaning check (confirm_risk), drops the risk; each dropped entry carries
    `why`, each kept one its `confidence`. Returns (kept, dropped)."""
    kept, dropped = [], []
    text = text if text is not None else (sources[0] if sources else "")
    for r in risks or []:
        if r["topic"] in ("none", "unanswered"):
            continue
        q = _norm(r.get("quote"))
        if not (len(q) >= MIN_EVIDENCE_CHARS and any(q in _norm(s) for s in sources if s)):
            dropped.append({**r, "why": "quote not found in the message or transcripts"})
            continue
        c = confirm_risk(r["topic"], r.get("quote"), text)
        (kept if c["ok"] else dropped).append({**r, "confidence": c["confidence"], "why": c["why"]})
    return kept, dropped


def place_holds(event, ctx, risks, wm):
    """Before the table acts: a risk with effect hold or approval is written down, so the money tools apply it
    whoever calls them. A hold is on each order in the message (it lasts until staff release it); with no order, on this
    case. The customer's words do not say which order a risk is about, so the careful reading is all of them."""
    from . import database as db, per_order
    orders = per_order.named_orders(ctx.get("issues"), ctx.get("requests"), event.get("order_id")) or [None]
    for r in risks:
        rule = POLICY.risk(r["topic"])
        if rule and rule["effect"] in ("hold", "approval"):
            for oid in orders:
                db.add_hold(event["id"], ctx["customer"]["id"], oid, rule["effect"], r["topic"], r["quote"])
            wm.note(f"Risk: {r['topic']}", f"{rule['effect']} on {' and '.join(o or 'this case' for o in orders)}",
                    why=f"the customer said \"{r['quote'][:120]}\"; {rule['label']}")


def apply_risks(event, ctx, plan, risks, wm):
    """After the table: each risk gives its team a case and a staff reason, and its sentence in the email. A hold
    the customer never mentioned (a disputed charge in the billing records) gets its case too."""
    cust = ctx["customer"]
    stated = {r["topic"] for r in risks}
    for h in plan.refused:
        if h.get("status") == "held" and h["topic"] not in stated:
            stated.add(h["topic"])
            risks = list(risks) + [{"topic": h["topic"], "quote": h["reason"], "from_records": True}]
    done = plan.notes.setdefault("risk_cases", [])
    for r in risks:
        rule = POLICY.risk(r["topic"])
        if not rule or r["topic"] in done:      # one case per risk, whoever raised it (first read, judge, agent)
            continue
        done.append(r["topic"])
        plan.match(f"R-{r['topic']}")
        plan.add(tools.create_case(event["id"], cust, f"Risk: {rule['label']}",
                                   (f"Records: {r['quote'][:200]}." if r.get("from_records") else
                                    f"The customer said: \"{r['quote'][:200]}\".") + f" Effect on money: {rule['effect']}. "
                                   f"Done so far: {', '.join(_short(a) for a in plan.actions) or 'nothing'}.",
                                   priority="high", team=rule["team"]))
        plan.hold(r["topic"], f"{rule['label']}: " + (r["quote"][:120] if r.get("from_records")
                                                       else f"\"{r['quote'][:120]}\""),
                  from_records=bool(r.get("from_records")))


def apply_judgment(event, ctx, plan, j, wm):
    """Apply the checked form, caution only. Returns the personal line (still to pass the output guardrail)."""
    from . import database as db
    cust, why = ctx["customer"], j["reason"] or "no reason given"
    closed = nothing_left_open(plan)        # judged on what the table did, before this answer adds anything
    if j["priority"] == "high":
        n = db.update("UPDATE cases SET priority='high' WHERE event_id=? AND source='agent' AND priority<>'high'",
                      (event["id"],))
        wm.note("Judge: raise priority", f"{n} case(s) set to high" if n else "no case to raise (none open, or "
                "already high)", why=why)
    if j["callback"] and not plan.notes.get("callback"):
        plan.match("J-callback")
        summary = (f"{cust['name']} ({cust['tier']}). The agent asked for a callback: {why}. "
                   f"Done so far: {', '.join(_short(a) for a in plan.actions) or 'nothing'}.")
        plan.add(tools.escalate(event["id"], cust, summary))
        cb = plan.add(tools.schedule_callback(event["id"], cust, 24))
        plan.notes["callback"] = {"who": "senior agent", "when": cb["when"], "reasons": [why]}
        wm.note("Judge: add callback", f"senior agent before {cb['when']}", why=why)
    if j["human_review"] and POLICY.risk(j.get("review_topic")):
        c = confirm_risk(j["review_topic"], j.get("evidence"), j.get("evidence") or "")
        if not c["ok"]:
            wm.note("Judge: risk dropped", j["review_topic"], why=c["why"])
            plan.notes.setdefault("caution_dropped", []).append(f"judge: {j['review_topic']} ({c['why']})")
            j = {**j, "review_topic": "", "human_review": j["human_review"] and not closed}
    if j["human_review"] and POLICY.risk(j.get("review_topic")):
        # A risk the first read missed: same handling as any risk (the evidence was already checked).
        apply_risks(event, ctx, plan, [{"topic": j["review_topic"], "quote": j["evidence"]}], wm)
        wm.note("Judge: risk", j["review_topic"], why=why)
    elif j["human_review"] and (missed := customer_requests.add_missed(
            plan, j.get("missed_request"), j.get("evidence"), redact(event.get("text") or "")[0])):
        # The second chance: the first read missed a request. One pass, no new routing: it goes to a person.
        plan.match("J-request")
        if not any(a["kind"] == "case" for a in plan.actions) or not plan.human_reasons:
            customer_requests.to_staff(event["id"], cust, plan, [missed], f"Found by the last check: {why}")
        wm.note("Judge: missed request", missed["kind"], why=why)
    elif j["human_review"] and closed:
        plan.notes.setdefault("caution_dropped", []).append(f"judge: {why}")
        wm.note("Judge: review dropped", "nothing left open",
                why=f"every action is done and nothing waits for a person; the request was: {why}")
    elif j["human_review"] and plan.human_reasons and not customer_requests.all_answered(
            plan.notes.get("requests") or []):
        plan.human_reasons.append(f"last check: {why}")       # the same person reads it: no second case
        wm.note("Judge: already with a person", "no second case", why=why)
    elif j["human_review"]:
        plan.match("J-human")
        plan.add(tools.create_case(event["id"], cust, "Review before closing: flagged by the agent",
                                   f"{why}. Check the case and the email before it is closed.", team="Customer Care"))
        plan.human_reasons.append(f"flagged for review: {why}")
        wm.note("Judge: send to a human", "review case", why=why)
    return j["personal_line"]
