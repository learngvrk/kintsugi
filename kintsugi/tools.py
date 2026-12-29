"""Agent tools. Every money-moving tool passes through the guardrail limit gate."""
from datetime import date, timedelta

from . import clock, database as db
from .policy import POLICY
from .tracing import traceable
from .guardrails import goodwill_profiles, limit_gate
from .promises import TEAM_FOLLOW_UP, find_in_transcript


def _now():
    return clock.now().isoformat(timespec="seconds")


def _check_amount(amount):
    """Money tools move money only for a positive amount. A wrong call fails loudly (the run goes to a human)."""
    if amount is None or isinstance(amount, bool) or float(amount) <= 0:
        raise ValueError(f"amount must be more than $0, got {amount!r}")


def _check_order(customer, order, amount=None):
    """The order must be this customer's, and a refund or replacement can't be worth more than the order."""
    if not order:
        raise ValueError("a refund or replacement needs the order")
    if order.get("customer_id") and order["customer_id"] != customer["id"]:
        raise ValueError(f"order {order['id']} belongs to {order['customer_id']}, not {customer['id']}")
    if amount is not None and float(amount) > float(order["amount"]):
        raise ValueError(f"${float(amount):g} is more than order {order['id']} cost (${float(order['amount']):g})")
    if amount is not None and paid_for_order(order["id"]) + float(amount) > float(order["amount"]):
        raise ValueError(f"order {order['id']} already has ${paid_for_order(order['id']):g} refunded or replaced "
                         f"(open or done); ${float(amount):g} more would be above its price")


def paid_for_order(order_id):
    """Refunds and replacements already made or waiting for staff on this order, by anyone (the customer_transactions
    view): an order is never paid back twice. A refund of a duplicate charge is not the order paid back."""
    return db.paid_back(order_id)


MONEY_OUT_KIND = {"refund": "refund", "credit": "credit", "replace": "replacement"}


def _held(kind, amount, h):
    """A money hold stops this action: nothing is written. The caller's Plan records why (handlers.Plan.add)."""
    return {"kind": kind, "amount": amount, "status": "held", "topic": h["topic"], "reason": h["why"],
            "source": h["source"]}


def _hold_for(event_id, customer, order_id):
    """Risks in rules/policy.yaml, enforced here so no caller (table, agent) can skip them: ('hold', h) means no
    money out; ('approval', h) means staff approve first; (None, None) means nothing applies."""
    h = db.money_hold(customer["id"], order_id, event_id)
    return (h["effect"], h) if h else (None, None)


def _gate(event_id, customer, kind, amount):
    """The tier limit for the TOTAL of this kind in the full message (docs/design/issues.md, decision 1). Returns
    ('auto' or 'needs_approval', the limit, what this message already paid out)."""
    earlier = sum(float(a["amount"] or 0) for a in db.get_actions(event_id=event_id, status="executed") if a["kind"] == kind)
    decision, limit = limit_gate(customer["tier"], kind, earlier + float(amount))
    return decision, limit, earlier


def _money_action(event_id, customer, kind, amount, detail, credit_type=None, needs_approval=False, order=None):
    """needs_approval=True: waits for staff whatever the tier limit. Writes the ledger row and the money-out row
    together (database.insert_money_action)."""
    _check_amount(amount)
    oid = _order_id(event_id, order)
    effect, h = _hold_for(event_id, customer, oid)
    if effect == "hold":
        return _held(kind, amount, h)
    decision, limit, earlier = _gate(event_id, customer, kind, amount)
    status = "executed" if decision == "auto" and not needs_approval and effect != "approval" else "pending_approval"
    aid = db.insert_money_action(
        (event_id, customer["id"], kind, amount, detail, status, _now(), "agent" if status == "executed" else None,
         credit_type, None),
        oid, MONEY_OUT_KIND[kind], credit_type=credit_type)
    r = {"action_id": aid, "kind": kind, "amount": amount, "status": status, "tier_limit": limit,
         "credit_type": credit_type, "order_id": oid, "earlier": earlier}
    if effect == "approval":
        r.update(held_by=h["topic"], hold_reason=h["why"])
    return r


def _order_id(event_id, order):
    if order:
        return order["id"]
    ev = db.get_event(event_id)
    return ev.get("order_id") if ev else None


def _d(text):
    return date.fromisoformat(text[:10]) if text else None


@traceable(name="get_order_details", run_type="tool")
def get_order_details(order, today=None):
    """Stage 2, in code: the order facts the rules need. Whether the order has been delivered and how many days
    past the promised date it is (delivered date, or today if still in transit) decide which late-delivery rule
    applies, not the LLM's reading of the message. Returns None when there is no order."""
    if not order:
        return None
    today = today or clock.today()
    promised, delivered = _d(order.get("promised_on")), _d(order.get("delivered_on"))
    late_by = ((delivered or today) - promised).days if promised else None
    return {"order_id": order["id"], "item": order["item"], "amount": order["amount"], "status": order["status"],
            "shipping_method": order.get("shipping_method"), "ordered_on": order.get("ordered_on"),
            "promised_on": order.get("promised_on"), "shipped_on": order.get("shipped_on"),
            "delivered_on": order.get("delivered_on"), "delivered": delivered is not None,
            "days_late": None if late_by is None else max(0, late_by),
            "carrier_status": order.get("carrier_status"),
            "fragile": POLICY.is_fragile(order["item"])}


def after_window(order):
    """Policy: after refund_window_days from delivery, only staff can approve a refund or a replacement. Returns why, or
    None inside the window. An order that has not arrived has no window (a late parcel can be sent again)."""
    delivered = _d(order.get("delivered_on"))
    days = (clock.today() - delivered).days if delivered else 0
    if days <= POLICY.refund_window_days:
        return None
    return f"outside the refund window: delivered {days} days ago (window {POLICY.refund_window_days} days)"


def _item_action(event_id, customer, kind, amount, detail, needs_approval, order):
    """Money or goods back for the item itself. The window is checked here, so no caller (table, agent) can skip it."""
    late = after_window(order)
    if late and late not in detail:
        detail = f"{detail}; {late}"
    r = _money_action(event_id, customer, kind, amount, detail, needs_approval=needs_approval or bool(late), order=order)
    if late and r["status"] == "pending_approval":
        r["after_window"] = late
    return r


def issue_refund(event_id, customer, amount, reason, order, needs_approval=False):
    """Refund to the ORIGINAL payment method only, at most what the customer paid for this order. After the refund window
    it waits for staff."""
    _check_order(customer, order, amount)
    return _item_action(event_id, customer, "refund", amount, f"Refund to original payment method: {reason}",
                        needs_approval, order)


def refund_duplicate_charge(event_id, customer, charge, needs_approval=False):
    """Refund ONE duplicate charge from the billing records (database.open_duplicate_charges): its amount, to the
    original payment method, once (the charge id is kept in actions.ref). Proven by the records, so it runs without
    staff up to the tier refund limit; above it, it waits like any refund."""
    if charge.get("customer_id") != customer["id"]:
        raise ValueError(f"charge {charge.get('id')} belongs to {charge.get('customer_id')}, not {customer['id']}")
    if charge["id"] not in {c["id"] for c in db.open_duplicate_charges(charge["order_id"])}:
        raise ValueError(f"charge {charge['id']} is not an open duplicate (already refunded, or the first charge)")
    _check_amount(charge["amount"])
    effect, h = _hold_for(event_id, customer, charge["order_id"])
    if effect == "hold":
        return _held("refund", charge["amount"], h)
    decision, limit, earlier = _gate(event_id, customer, "refund", charge["amount"])
    status = "executed" if decision == "auto" and not needs_approval and effect != "approval" else "pending_approval"
    aid = db.insert_money_action(
        (event_id, customer["id"], "refund", charge["amount"],
         f"Refund of duplicate charge {charge['id']} on order {charge['order_id']} to the original payment method",
         status, _now(), "agent" if status == "executed" else None, None, charge["id"]),
        charge["order_id"], "refund", reverses=charge["id"])
    return {"action_id": aid, "kind": "refund", "amount": charge["amount"], "status": status, "tier_limit": limit,
            "ref": charge["id"], "duplicate_charge": True, "order_id": charge["order_id"],
            "earlier": earlier}


def send_replacement(event_id, customer, order, reason, return_label=False, needs_approval=False):
    """return_label: the customer sends the faulty item back with a prepaid label (non-fragile items above
    RETURN_REQUIRED_ABOVE in rules/decision_table.yaml). Fragile and low-value items are not returned.
    After the refund window it waits for staff."""
    _check_order(customer, order, order["amount"])
    r = _item_action(event_id, customer, "replace", order["amount"],
                     f"Express replacement of {order['item']}: {reason}" + ("; return label" if return_label else ""),
                     needs_approval, order)
    r["return_label"] = return_label
    return r


def apply_credit(event_id, customer, amount, reason, *, goodwill, needs_approval=False, order=None):
    """Store credit. `goodwill` must be given by every caller:
    - None: paying a credit an agent already promised (credit_type 'promised', no cap);
    - {"scope": "profile" | "account"}: a goodwill credit (credit_type 'goodwill'). Two rules hold here, whoever
      calls the tool (offline planner or the live LLM):
      1. No stacking: credits in this case may not go above the tier's goodwill amount (a promised credit counts
         toward it). Too much -> status 'refused' with the most still allowed; nothing is written.
      2. Goodwill cap from the credit ledger (not from memory): over the cap -> status 'capped', nothing is
         written; the caller escalates instead. The check and the write are one database transaction."""
    _check_amount(amount)
    if goodwill is None:
        return _money_action(event_id, customer, "credit", amount, f"Store credit (promised): {reason}", "promised",
                             order=order)
    effect, h = _hold_for(event_id, customer, _order_id(event_id, order))
    if effect == "hold":
        return _held("credit", amount, h)
    needs_approval = needs_approval or effect == "approval"
    scope = goodwill.get("scope", "account")
    already = sum(float(c["amount"] or 0) for c in db.credits_for_event(event_id))
    allowed = max(0.0, POLICY.goodwill_for(customer["tier"]) - already)
    if float(amount) > allowed:
        return {"kind": "credit", "amount": amount, "status": "refused", "max_allowed": allowed,
                "reason": f"no stacking: credits in this case already total ${already:g}; "
                          f"the {customer['tier']} goodwill amount allows ${allowed:g} more"}
    decision, limit, earlier = _gate(event_id, customer, "credit", amount)
    status = "executed" if decision == "auto" and not needs_approval else "pending_approval"
    row = (event_id, customer["id"], "credit", amount, f"Store credit (goodwill): {reason}", status, _now(),
           "agent" if status == "executed" else None, "goodwill")
    aid, given = db.insert_goodwill_credit(goodwill_profiles(customer, scope), POLICY.goodwill_cap,
                                           POLICY.goodwill_window_days, row, _order_id(event_id, order))
    if aid is None:
        return {"kind": "credit", "amount": amount, "status": "capped", "given": given, "cap": POLICY.goodwill_cap,
                "scope": scope}
    return {"action_id": aid, "kind": "credit", "amount": amount, "status": status, "tier_limit": limit,
            "credit_type": "goodwill", "given_before": given, "order_id": _order_id(event_id, order), "earlier": earlier}


TEAMS = ("Logistics", "Order to Cash", "Quality", "Customer Care")
_TEAM_WORDS = [("Logistics", ("carrier", "deliver", "depot", "hub", "shipment", "tracking", "courier", "late")),
               ("Order to Cash", ("refund", "credit", "billing", "invoice", "payment", "charge")),
               ("Quality", ("damage", "defect", "broken", "cracked", "dent", "leak", "faulty", "crackl"))]


def route_team(title, summary=""):
    """Which internal team gets a ticket: by its wording, Customer Care if nothing matches."""
    text = f"{title} {summary}".lower()
    return next((team for team, words in _TEAM_WORDS if any(w in text for w in words)), "Customer Care")


def open_ticket(event_id, customer_id, team, title, summary, priority="normal", source="routing"):
    """An internal service ticket: work a person on a team must do, with an owner and a concrete ask (workflow
    spec, Tickets). In production it would be created in the ticketing system (for example ServiceNow) through
    its API or an MCP server. source='fulfilment' rows are system requests, not tickets (see _fulfil)."""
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


def escalate(event_id, customer, summary, who="senior agent", ticket=None):
    """A queue item with a deadline, not an approval (workflow spec, decision 1): the senior team picks it up and
    calls the customer. Only money above the tier limit waits for approval."""
    aid = db.execute(
        "INSERT INTO actions (event_id, customer_id, kind, amount, detail, status, created_at, decided_by)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (event_id, customer["id"], "escalate", None, summary, "executed", _now(), "agent"))
    title, ask = ticket or (f"Call the customer: {who} review", f"Call {customer['name']} within 24 hours. {summary}")
    open_ticket(event_id, customer["id"], "Customer Care", title, ask, "high", source="escalation")
    return {"action_id": aid, "kind": "escalate", "status": "executed", "who": who}


def schedule_callback(event_id, customer, within_hours, who="senior agent"):
    due = clock.now() + timedelta(hours=within_hours)
    when = due.strftime("%a %d %b, %H:%M")
    aid = db.execute(
        "INSERT INTO actions (event_id, customer_id, kind, amount, detail, status, created_at, decided_by)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (event_id, customer["id"], "callback", None, f"Callback by {who} before {when}", "executed", _now(), "agent"))
    # A promise Kintsugi makes is a business record: open until the callback is done, so the next case sees it.
    db.execute("INSERT INTO promises (customer_id, promise, due_on, kept, kind) VALUES (?,?,?,0,'callback')",
               (customer["id"], f"Callback by {who} before {when}", due.date().isoformat()))
    return {"action_id": aid, "kind": "callback", "status": "executed", "when": when}


def record_promise(customer_id, promise, kept):
    """A promise (promises.Promise) found in a transcript becomes a record in the promises table: kept if it was
    paid in this case, open if it is still waiting (for staff approval, say), so it is never honoured twice or
    forgotten. A promise that is already a record is only marked kept."""
    if promise.id is None:
        promise.id = db.execute("INSERT INTO promises (customer_id, promise, due_on, kept, kind) VALUES (?,?,?,?,?)",
                                (customer_id, promise.text, promise.due_on, 1 if kept else 0, promise.kind))
    elif kept:
        db.execute("UPDATE promises SET kept=1 WHERE id=?", (promise.id,))


FOLLOW_UP = {
    ("refund", True): "your refund of ${amount:g} has been approved and is on its way to your original payment method",
    ("credit", True): "a ${amount:g} credit has been approved and added to your account",
    ("replace", True): "your replacement has been approved and will ship by express delivery",
}


def decide(action_id, approve, staff="staff"):
    """Human-in-the-loop: staff approves or rejects a pending action (only money above the tier limit waits).
    The decision changes what the first email said ("needs a quick approval"), so it sends a follow-up email
    either way (workflow spec: a follow-up goes out when an outcome changes).
    An action is decided once: only a pending one can change, so a double click, or Approve after Reject, does
    nothing. Returns True if this call decided it, False if it was already decided."""
    changed = db.decide_action(action_id, approve, staff)
    if not changed:
        return False
    a = db.q("SELECT * FROM actions WHERE id=?", (action_id,))
    if not a or a[0]["kind"] not in {"refund", "credit", "replace"}:
        return True
    a = a[0]
    if approve:
        _fulfil(a)
    from .emails import follow_up   # templates/emails.yaml
    cust = db.get_customer(a["customer_id"])
    if approve:
        news = FOLLOW_UP[(a["kind"], True)].format(amount=a["amount"] or 0)
    else:
        news = "a senior teammate has reviewed your request and will contact you directly to agree the next step"
    subject, body = follow_up(cust, news[:1].upper() + news[1:] + ".")
    db.queue_email(a["event_id"], a["customer_id"], "follow_up", subject, body)
    return True




def fulfilment_tickets(event_id, order=None, root_causes=(), history=(), facts=None, parts=()):
    """Stage 6, routing in code: a ticket opens only when a team must do something, and it says what
    (workflow spec, Tickets). The root cause itself is data on the case, not a ticket. Lanes are unchanged.
    parts: the orders of a message about several orders (Plan.parts); each one gets its own order tickets."""
    executed = db.get_actions(event_id=event_id, status="executed")
    for a in executed:
        _fulfil(a)
    ev = db.get_event(event_id)
    cust = ev["customer_id"]
    oid = order["id"] if order else None
    # A promised credit that was never applied: a coaching item for the human agent's team lead.
    for a in executed:
        if a["kind"] == "credit" and (a.get("credit_type") == "promised"):
            open_ticket(event_id, cust, "Customer Care", f"Promise not kept: {oid or 'account'}",
                        f"An agent promised: {a['detail'].split('Promised credit: ', 1)[-1]}. It was never applied after "
                        "the conversation. Review with the agent's team lead as a coaching item (human agent training).")
    for p in parts or [{"order": order, "causes": root_causes, "facts": facts}]:
        if p["order"]:
            _order_tickets(event_id, cust, p["order"], p["causes"], history, p["facts"])


def _order_tickets(event_id, cust, order, root_causes, history, facts):
    """The tickets about one order, from the actions on that order."""
    oid = order["id"]
    done = db.order_actions(event_id, oid)
    same = [h for h in history if h.get("order_id") == oid]
    # An agent promised a follow-up to another team in the transcript: that promise needs an owner.
    for h in same:
        for p in find_in_transcript(h):
            if p.kind == TEAM_FOLLOW_UP:
                open_ticket(event_id, cust, p.team, f"Do what was promised: {oid}",
                            f'Promised to the customer on the {h["channel"]} on {h["created_at"][:10]}: "{p.quote}". '
                            "Carry it out and confirm on the case.")
    # Late delivery caused by the carrier: recover the goodwill we paid. Only for an order that was delivered late
    # (order record), never for one still in transit.
    paid = sum(float(a["amount"] or 0) for a in done if a["status"] == "executed" and a["kind"] == "credit")
    late_delivered = bool(facts and facts["delivered"] and (facts["days_late"] or 0) > 0)
    if (late_delivered and "late_delivery" in root_causes and paid
            and any("carrier" in (h.get("transcript") or "").lower() for h in same)):
        open_ticket(event_id, cust, "Logistics", f"File a carrier claim: {oid}",
                    f"{order['item']} arrived late because of the carrier. File a claim for the ${paid:g} credited "
                    "to the customer.")
    fixed = any(a["kind"] in ("refund", "replace") for a in done)
    if fixed and {"damaged_item", "defective_item"} & set(root_causes):   # not while a photo is awaited
        open_ticket(event_id, cust, "Quality", f"Check batch and packaging: {oid}",
                    f"{order['item']} arrived damaged or faulty. Check the batch and the packaging.")


def _fulfil(a):
    """Fulfilment request, not a ticket: the system that carries out an executed action (billing posts the credit,
    the warehouse ships the replacement). No person has to decide anything, so it is kept apart from tickets
    (source='fulfilment'). In production this is an API call or an event on a queue."""
    db.mark_paid(a["id"])   # the money-out record: billing / the warehouse has been asked to carry it out
    if a["kind"] in ("refund", "credit"):
        open_ticket(a["event_id"], a["customer_id"], "Order to Cash",
                    f"Post {a['kind']} ${a['amount']:g}", a["detail"], source="fulfilment")
    elif a["kind"] == "replace":
        open_ticket(a["event_id"], a["customer_id"], "Logistics", "Ship express replacement", a["detail"],
                    source="fulfilment")
        if "return label" in (a["detail"] or ""):
            open_ticket(a["event_id"], a["customer_id"], "Logistics", "Email a prepaid return label",
                        "Customer returns the faulty item once the replacement arrives.", source="fulfilment")
