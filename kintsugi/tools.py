"""Agent tools. Every money-moving tool passes through the guardrail limit gate."""
from datetime import datetime, timedelta

from . import database as db
from .config import GOODWILL_CAP
from .guardrails import goodwill_gate, limit_gate


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _money_action(event_id, customer, kind, amount, detail):
    decision, limit = limit_gate(customer["tier"], kind, amount)
    status = "executed" if decision == "auto" else "pending_approval"
    aid = db.execute(
        "INSERT INTO actions (event_id, customer_id, kind, amount, detail, status, created_at, decided_by)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (event_id, customer["id"], kind, amount, detail, status, _now(), "agent" if status == "executed" else None))
    return {"action_id": aid, "kind": kind, "amount": amount, "status": status, "tier_limit": limit}


def issue_refund(event_id, customer, amount, reason):
    """Refund to the ORIGINAL payment method only."""
    return _money_action(event_id, customer, "refund", amount, f"Refund to original payment method: {reason}")


def send_replacement(event_id, customer, order, reason):
    return _money_action(event_id, customer, "replace", order["amount"],
                         f"Express replacement of {order['item']}: {reason}")


def apply_credit(event_id, customer, amount, reason, *, goodwill):
    """Store credit. `goodwill` must be given by every caller:
    - None: paying a credit an agent already promised (not goodwill, no cap);
    - {"episodes": [...], "scope": "profile" | "account"}: a goodwill credit, checked against the goodwill cap here,
      so the cap holds whoever calls the tool (mock planner or the live LLM).
    Over the cap -> nothing is written and status 'capped' comes back; the caller escalates instead."""
    if goodwill is not None:
        decision, given = goodwill_gate(customer, goodwill.get("episodes") or [], goodwill.get("scope", "account"))
        if decision == "capped":
            return {"kind": "credit", "amount": amount, "status": "capped", "given": given,
                    "cap": GOODWILL_CAP, "scope": goodwill.get("scope", "account")}
    return _money_action(event_id, customer, "credit", amount, f"Store credit: {reason}")


def create_case(event_id, customer, title, summary, priority="normal"):
    cid = db.execute(
        "INSERT INTO cases (event_id, customer_id, title, priority, summary, status, created_at) VALUES (?,?,?,?,?,?,?)",
        (event_id, customer["id"], title, priority, summary, "open", _now()))
    db.execute("INSERT INTO actions (event_id, customer_id, kind, amount, detail, status, created_at, decided_by)"
               " VALUES (?,?,?,?,?,?,?,?)",
               (event_id, customer["id"], "case", None, f"Case #{cid}: {title}", "executed", _now(), "agent"))
    return {"case_id": cid, "kind": "case", "status": "executed"}


def escalate(event_id, customer, summary):
    aid = db.execute(
        "INSERT INTO actions (event_id, customer_id, kind, amount, detail, status, created_at, decided_by)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (event_id, customer["id"], "escalate", None, summary, "pending_approval", _now(), None))
    return {"action_id": aid, "kind": "escalate", "status": "pending_approval"}


def schedule_callback(event_id, customer, within_hours, who="senior agent"):
    when = (datetime.now() + timedelta(hours=within_hours)).strftime("%a %d %b, %H:%M")
    aid = db.execute(
        "INSERT INTO actions (event_id, customer_id, kind, amount, detail, status, created_at, decided_by)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (event_id, customer["id"], "callback", None, f"Callback by {who} before {when}", "executed", _now(), "agent"))
    return {"action_id": aid, "kind": "callback", "status": "executed", "when": when}


def mark_promise_kept(customer_id, promise=None):
    """Structured promise: mark it kept. Promise found in a transcript (promise['id'] is None): record it as kept,
    so it is not honoured twice."""
    if promise and promise.get("id") is None:
        db.execute("INSERT INTO promises (customer_id, promise, due_on, kept) VALUES (?,?,?,1)",
                   (customer_id, promise["promise"], promise.get("due_on")))
    else:
        db.execute("UPDATE promises SET kept=1 WHERE customer_id=?", (customer_id,))


def decide(action_id, approve, staff="staff"):
    """Human-in-the-loop: staff approves or rejects a pending action."""
    db.execute("UPDATE actions SET status=?, decided_by=? WHERE id=?",
               ("executed" if approve else "rejected", staff, action_id))
