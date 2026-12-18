"""Agent tools. Every money-moving tool passes through the guardrail limit gate."""
from datetime import datetime, timedelta

from . import database as db
from .config import GOODWILL_AMOUNT, GOODWILL_CAP, GOODWILL_WINDOW_DAYS
from .guardrails import goodwill_profiles, limit_gate


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _money_action(event_id, customer, kind, amount, detail, credit_type=None):
    decision, limit = limit_gate(customer["tier"], kind, amount)
    status = "executed" if decision == "auto" else "pending_approval"
    aid = db.execute(
        "INSERT INTO actions (event_id, customer_id, kind, amount, detail, status, created_at, decided_by, credit_type)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (event_id, customer["id"], kind, amount, detail, status, _now(), "agent" if status == "executed" else None,
         credit_type))
    return {"action_id": aid, "kind": kind, "amount": amount, "status": status, "tier_limit": limit,
            "credit_type": credit_type}


def issue_refund(event_id, customer, amount, reason):
    """Refund to the ORIGINAL payment method only."""
    return _money_action(event_id, customer, "refund", amount, f"Refund to original payment method: {reason}")


def send_replacement(event_id, customer, order, reason):
    return _money_action(event_id, customer, "replace", order["amount"],
                         f"Express replacement of {order['item']}: {reason}")


def apply_credit(event_id, customer, amount, reason, *, goodwill):
    """Store credit. `goodwill` must be given by every caller:
    - None: paying a credit an agent already promised (credit_type 'promised', no cap);
    - {"scope": "profile" | "account"}: a goodwill credit (credit_type 'goodwill'). Two rules hold here, whoever
      calls the tool (offline planner or the live LLM):
      1. No stacking: credits in this case may not go above the tier's goodwill amount (a promised credit counts
         toward it). Too much -> status 'refused' with the most still allowed; nothing is written.
      2. Goodwill cap from the credit ledger (not from memory): over the cap -> status 'capped', nothing is
         written; the caller escalates instead. The check and the write are one database transaction."""
    if goodwill is None:
        return _money_action(event_id, customer, "credit", amount, f"Store credit (promised): {reason}", "promised")
    scope = goodwill.get("scope", "account")
    already = sum(float(c["amount"] or 0) for c in db.credits_for_event(event_id))
    allowed = max(0.0, GOODWILL_AMOUNT.get(customer["tier"], GOODWILL_AMOUNT["Bronze"]) - already)
    if float(amount) > allowed:
        return {"kind": "credit", "amount": amount, "status": "refused", "max_allowed": allowed,
                "reason": f"no stacking: credits in this case already total ${already:g}; "
                          f"the {customer['tier']} goodwill amount allows ${allowed:g} more"}
    decision, limit = limit_gate(customer["tier"], "credit", amount)
    status = "executed" if decision == "auto" else "pending_approval"
    row = (event_id, customer["id"], "credit", amount, f"Store credit (goodwill): {reason}", status, _now(),
           "agent" if status == "executed" else None, "goodwill")
    aid, given = db.insert_goodwill_credit(goodwill_profiles(customer, scope), GOODWILL_CAP, GOODWILL_WINDOW_DAYS, row)
    if aid is None:
        return {"kind": "credit", "amount": amount, "status": "capped", "given": given, "cap": GOODWILL_CAP,
                "scope": scope}
    return {"action_id": aid, "kind": "credit", "amount": amount, "status": status, "tier_limit": limit,
            "credit_type": "goodwill", "given_before": given}


TEAMS = ("Logistics", "Order to Cash", "Quality", "Customer Care")
_TEAM_WORDS = [("Logistics", ("carrier", "deliver", "depot", "hub", "shipment", "tracking", "courier", "late")),
               ("Order to Cash", ("refund", "credit", "billing", "invoice", "payment", "charge")),
               ("Quality", ("damage", "defect", "broken", "cracked", "dent", "leak", "faulty", "crackl"))]


def route_team(title, summary=""):
    """Which internal team gets a ticket: by its wording, Customer Care if nothing matches."""
    text = f"{title} {summary}".lower()
    return next((team for team, words in _TEAM_WORDS if any(w in text for w in words)), "Customer Care")


def open_ticket(event_id, customer_id, team, title, summary, priority="normal", source="routing"):
    """An internal service ticket for a team. In production this would be created in the ticketing
    system (for example ServiceNow) through its API or an MCP server."""
    return db.execute(
        "INSERT INTO cases (event_id, customer_id, title, priority, summary, status, created_at, team, source)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (event_id, customer_id, title, priority, summary, "open", _now(), team, source))


def create_case(event_id, customer, title, summary, priority="normal", team=None):
    team = team if team in TEAMS else route_team(title, summary)
    cid = open_ticket(event_id, customer["id"], team, title, summary, priority, source="agent")
    db.execute("INSERT INTO actions (event_id, customer_id, kind, amount, detail, status, created_at, decided_by)"
               " VALUES (?,?,?,?,?,?,?,?)",
               (event_id, customer["id"], "case", None, f"Case #{cid}: {title}", "executed", _now(), "agent"))
    return {"case_id": cid, "kind": "case", "status": "executed"}


def escalate(event_id, customer, summary):
    aid = db.execute(
        "INSERT INTO actions (event_id, customer_id, kind, amount, detail, status, created_at, decided_by)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (event_id, customer["id"], "escalate", None, summary, "pending_approval", _now(), None))
    open_ticket(event_id, customer["id"], "Customer Care", "Senior agent review", summary, "high", source="escalation")
    return {"action_id": aid, "kind": "escalate", "status": "pending_approval"}


def schedule_callback(event_id, customer, within_hours, who="senior agent"):
    due = datetime.now() + timedelta(hours=within_hours)
    when = due.strftime("%a %d %b, %H:%M")
    aid = db.execute(
        "INSERT INTO actions (event_id, customer_id, kind, amount, detail, status, created_at, decided_by)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (event_id, customer["id"], "callback", None, f"Callback by {who} before {when}", "executed", _now(), "agent"))
    # A promise Kintsugi makes is a business record: open until the callback is done, so the next case sees it.
    db.execute("INSERT INTO promises (customer_id, promise, due_on, kept) VALUES (?,?,?,0)",
               (customer["id"], f"Callback by {who} before {when}", due.date().isoformat()))
    return {"action_id": aid, "kind": "callback", "status": "executed", "when": when}


def record_promise(customer_id, promise, kept):
    """A promise found in a transcript becomes a record in the promises table: kept if it was paid in this case,
    open if it is still waiting (for staff approval, say), so it is never honoured twice or forgotten."""
    if promise.get("id") is None:
        db.execute("INSERT INTO promises (customer_id, promise, due_on, kept) VALUES (?,?,?,?)",
                   (customer_id, promise["promise"], promise.get("due_on"), 1 if kept else 0))
    elif kept:
        db.execute("UPDATE promises SET kept=1 WHERE id=?", (promise["id"],))


FOLLOW_UP = {
    ("refund", True): "your refund of ${amount:g} has been approved and is on its way to your original payment method",
    ("credit", True): "a ${amount:g} credit has been approved and added to your account",
    ("replace", True): "your replacement has been approved and will ship by express delivery",
}


def decide(action_id, approve, staff="staff"):
    """Human-in-the-loop: staff approves or rejects a pending action. A money or replacement decision
    sends the customer a follow-up email, so the promise in the first email is closed either way."""
    db.execute("UPDATE actions SET status=?, decided_by=? WHERE id=?",
               ("executed" if approve else "rejected", staff, action_id))
    a = db.q("SELECT * FROM actions WHERE id=?", (action_id,))
    if not a or a[0]["kind"] not in {"refund", "credit", "replace"}:
        return
    a = a[0]
    if approve:
        _fulfil(a)
    cust = db.get_customer(a["customer_id"])
    first = cust["name"].split()[0] if cust else "there"
    if approve:
        news = FOLLOW_UP[(a["kind"], True)].format(amount=a["amount"] or 0)
    else:
        news = "a senior teammate has reviewed your request and will contact you directly to agree the next step"
    db.queue_email(a["event_id"], a["customer_id"], "follow_up", "An update on your request",
                   f"Hi {first}, {news}. Thank you for your patience.")


def fulfilment_tickets(event_id, order=None, root_causes=()):
    """Routing in code, after the agent acted: each executed money action goes to the team that carries it out,
    and each root cause goes to the team that owns it. These are not agent decisions, so lanes are unchanged."""
    for a in db.get_actions(event_id=event_id, status="executed"):
        _fulfil(a)
    ev = db.get_event(event_id)
    oid = order["id"] if order else None
    if oid and "late_delivery" in root_causes:
        open_ticket(event_id, ev["customer_id"], "Logistics", f"Late delivery root cause: {oid}",
                    f"{order['item']} arrived late. Check the carrier report and why no delay notice was sent.")
    if oid and {"damaged_item", "defective_item"} & set(root_causes):
        open_ticket(event_id, ev["customer_id"], "Quality", f"Damaged or faulty item: {oid}",
                    f"{order['item']}: check the batch and the packaging.")
    if "broken_promise" in root_causes:
        open_ticket(event_id, ev["customer_id"], "Customer Care", f"Promise not kept{f': {oid}' if oid else ''}",
                    "A promise made to the customer was not carried out. Review with the agent's team lead.")


def _fulfil(a):
    if a["kind"] in ("refund", "credit"):
        open_ticket(a["event_id"], a["customer_id"], "Order to Cash",
                    f"Post {a['kind']} ${a['amount']:g}", a["detail"])
    elif a["kind"] == "replace":
        open_ticket(a["event_id"], a["customer_id"], "Logistics", "Ship express replacement", a["detail"])
