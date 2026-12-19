"""The decision table from the workflow spec (docs/workflow.md), in code.

Every case runs the same stages; this module is stage 4 (decide) and the must-do half of stage 5 (act).
Each row D1-D10 says which situation it covers and which actions ALWAYS happen when it matches. Several rows
can match one case (Marcus: D2 + D3 + D6); their must-do actions all run. The LLM (live mode) only reads the
messy text before this (signals) and may add may-do actions after it.

Mock and live share this code: the table IS the rules engine (decision 7 of the spec).
"""
import re
from datetime import date

from . import database as db, memory, tools
from .config import GOODWILL_AMOUNT, GOODWILL_WINDOW_DAYS

ACCOUNT_POLICY = "Goodwill credits on business accounts"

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


def goodwill_scope(policies):
    """Policy decides how the goodwill cap counts: per profile if the business-account policy was retrieved."""
    return "profile" if any(p["title"] == ACCOUNT_POLICY for p in policies) else "account"


def _amount(text, default=10.0):
    m = re.search(r"\$(\d+(?:\.\d+)?)", text)
    return float(m.group(1)) if m else default


class Plan:
    """What the table decided and did: the actions (ledger rows), the rows that matched, and why a human is
    needed (if at all). The email, the tickets and the lane are all built from this, never from LLM text."""

    def __init__(self):
        self.actions, self.rows, self.human_reasons, self.notes, self.refused = [], [], [], {}, []

    def match(self, row):
        if row not in self.rows:
            self.rows.append(row)

    def add(self, r):
        if r is not None:
            self.actions.append(r)
        return r


def decide_and_act(event, ctx, s, policies, wm, episodes):
    """Run the must-do actions of every row that matches. Returns a Plan."""
    plan = Plan()
    why = lambda row, step, detail, reason: (plan.match(row), wm.note(f"Decide ({row}): {step}", detail, why=reason))
    eid, cust, order = event["id"], ctx["customer"], ctx["order"]
    tier = cust["tier"]
    causes, wants = set(s["root_causes"]), set(s.get("wants", []))

    # D2: a promised credit that was never applied (open promise row, or found in a transcript): pay it now.
    for p in ctx["open_promises"] + ctx.get("transcript_promises", []):
        if "credit" in p["promise"].lower() and "$" in p["promise"]:
            amt = _amount(p["promise"])
            r = plan.add(tools.apply_credit(eid, cust, amt, f"Promised credit: {p['promise']}", goodwill=None))
            tools.record_promise(cust["id"], p, kept=r["status"] == "executed")
            r["promise"] = p
            why("D2", "pay promised credit", f"${amt:g}",
                f"promise in the {p['source']} was never applied" if p.get("source") else f"open promise '{p['promise']}'")
            if r["status"] != "executed":
                plan.notes["unpaid_promise"] = True
        elif "callback" in p["promise"].lower() and (p.get("due_on") or "9999") < date.today().isoformat():
            causes.add("broken_promise")
            plan.notes["unpaid_promise"] = True
            why("D6", "overdue callback", p["promise"], f"due {p['due_on']}, still open")

    # D8: damaged or defective item. Refund if asked, else replacement. Above the tier limit: waits for approval.
    if order and causes & {"damaged_item", "defective_item"}:
        if "refund" in wants:
            r = plan.add(tools.issue_refund(eid, cust, order["amount"], f"{order['item']}: {'/'.join(sorted(causes))}"))
            why("D8", "refund", f"${order['amount']:g} ({r['status']})", "damaged or defective item; customer asked for a refund")
        else:
            r = plan.add(tools.send_replacement(eid, cust, order, "/".join(sorted(causes))))
            why("D8", "replacement", f"{order['item']} ({r['status']})", "damaged or defective item; no refund asked for")
        if r["status"] == "pending_approval":
            plan.human_reasons.append(f"{r['kind']} ${r['amount']:g} is above the {tier} limit of ${r['tier_limit']}")

    # D3 / D4 / D5: late delivery -> goodwill at the tier amount (promised credit counts toward it), cap from ledger.
    late = order and "late_delivery" in causes and "delayed_shipment" not in causes and (
        "late" in (order["status"] or "") or s["sentiment"] == "negative")
    if late:
        promised = sum(float(a["amount"]) for a in plan.actions
                       if a["kind"] == "credit" and a.get("credit_type") == "promised" and a["status"] != "rejected")
        amt = GOODWILL_AMOUNT[tier] - promised
        scope = goodwill_scope(policies)
        if amt <= 0:
            why("D3", "no extra goodwill", "skip", f"the promised ${promised:g} already meets the {tier} amount "
                                                  f"of ${GOODWILL_AMOUNT[tier]}")
        else:
            r = tools.apply_credit(eid, cust, amt, "Late-delivery goodwill" + (" top-up" if promised else ""),
                                   goodwill={"scope": scope})
            if r["status"] == "capped":
                why("D4", "goodwill cap reached", "no credit; review case",
                    f"the ledger shows {r['given']} goodwill credit(s) for this {scope} in {GOODWILL_WINDOW_DAYS} days")
                plan.add(tools.create_case(eid, cust, "Goodwill cap reached: review",
                                           f"Late delivery on {order['id']}, but {cust['name']} already received goodwill "
                                           f"in the last {GOODWILL_WINDOW_DAYS} days. Decide a non-monetary gesture.",
                                           team="Customer Care"))
                plan.human_reasons.append("goodwill cap reached")
            else:
                plan.add(r)
                why("D3", "goodwill credit", f"${amt:g}",
                    (f"top-up from the promised ${promised:g} to the {tier} amount; " if promised else f"{tier} amount; ")
                    + f"{r.get('given_before', 0)} goodwill credit(s) before in the ledger for this {scope}")
                # D5: account context comes from episodic memory (what happened to OTHER people on the account).
                others = memory.goodwill_in_episodes(episodes) - memory.goodwill_in_episodes(episodes, customer_id=cust["id"])
                if scope == "profile" and others > 0:
                    acct = db.account_of(cust["id"])
                    plan.add(tools.create_case(
                        eid, cust, f"Check deliveries to account {acct}",
                        f"Second late order on {acct} in {GOODWILL_WINDOW_DAYS} days: {order['id']} ({cust['name']}); "
                        f"another profile already received {others} goodwill credit(s). Check the carrier and depot "
                        "for this account.", priority="high", team="Logistics"))
                    why("D5", "account pattern", f"high-priority case for {acct}",
                        f"episodic memory: another profile on this account got {others} goodwill credit(s); "
                        f"policy '{ACCOUNT_POLICY}': this person still gets their own")

    # D7: not yet arrived -> carrier trace with the next update date.
    if order and "delayed_shipment" in causes:
        plan.add(tools.create_case(eid, cust, f"Carrier trace for {order['id']}",
                                   f"{order['item']} delayed in transit; {s['urgency']} urgency. Send the customer a "
                                   "tracking update within 24 hours" + ("; offer express re-ship if it will miss their date"
                                                                       if s["urgency"] == "high" else "") + ".",
                                   priority="high" if s["urgency"] == "high" else "normal", team="Logistics"))
        plan.notes["tracking_update"] = True
        why("D7", "carrier trace", order["id"], "shipment still in transit and late")

    # D6: escalate + callback when a promise can't be paid now, 2+ contacts, or the customer may leave.
    reasons = [txt for txt, hit in [("a promise we still can't keep", plan.notes.get("unpaid_promise")),
                                    (f"{ctx['repeat_contacts']} contacts on this order", ctx["repeat_contacts"] >= 2),
                                    ("high churn risk", s.get("churn_risk") == "high")] if hit]
    if reasons:
        who = "supervisor" if tier == "Gold" and s.get("churn_risk") == "high" else "senior agent"
        summary = (f"{cust['name']} ({tier}). Why: {'; '.join(reasons)}. Causes: {', '.join(sorted(causes))}. "
                   f"Done so far: {', '.join(_short(a) for a in plan.actions) or 'nothing'}.")
        plan.add(tools.escalate(eid, cust, summary, who=who))
        cb = plan.add(tools.schedule_callback(eid, cust, 24, who))
        plan.notes["callback"] = {"who": who, "when": cb["when"], "reasons": reasons}
        why("D6", "escalate + callback", f"{who} before {cb['when']}", "; ".join(reasons))

    # D9 / D10: nothing to fix.
    if not plan.actions:
        if s["sentiment"] == "negative":
            plan.add(tools.create_case(eid, cust, "Review feedback: no rule matched", event["text"][:160],
                                       team="Customer Care"))
            plan.human_reasons.append("root cause other: routed to a human agent")
            why("D10", "route to a human agent", "review case", f"negative, causes={sorted(causes)}, no row matched")
        else:
            why("D9", "log compliment" if s["sentiment"] == "positive" else "log feedback", "no action",
                "positive or neutral feedback with no issue")
    return plan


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


def _short(a):
    return a["kind"] + (f" ${a['amount']:g}" if a.get("amount") else "")


def lane(plan, held=False):
    """Stage 8: the lane comes from the ledger. Needs human = something waits on a person before the customer's
    issue can move. Actions created = a team has follow-up work (case or callback). Routing tickets don't count."""
    if held or plan.human_reasons or any(a["status"] == "pending_approval" for a in plan.actions):
        return "needs_human"
    if any(a["kind"] in ("case", "callback", "escalate") for a in plan.actions):
        return "actions_created"
    return "auto_resolved"
