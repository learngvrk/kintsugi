"""Stages 3 to 5 and 8 of the workflow spec (docs/workflow.md): map signals to the fixed lists, run the
decision table, pick the lane.

The decision table itself is data: rules/decision_table.yaml, walked by kintsugi/rules.py, with one small
handler per action in kintsugi/handlers.py. Several rows can match one case (Marcus: D2 + D3 + D6); their
must-do actions all run. The LLM (live mode) only reads the messy text before this (signals) and may add
may-do actions after it. Mock and live share this code (decision 7 of the spec).
"""
import re

from . import clock, rules
from .facts import build_facts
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
