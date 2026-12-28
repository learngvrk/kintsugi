"""The request list: what the customer asks for, held from the first read to the close (docs/design/requests.md).

    first read lists the requests (LLM)  ->  table and agent act  ->  code checks that each request has an answer

- The list starts in the first LLM read (signals). Code keeps a request only if its quote is in the message.
- The agent behind the rules can add detail (order, reason, record) or add a request. It can't remove one.
- `settle` gives each request ONE state, from the ledger and the money records, never from LLM text.
- A case may close on its own only when no request is open. An open request goes to staff in one case, and the email
  names it. No LLM decides this.
"""
import re

from . import database as db

KINDS = ("refund", "replacement", "credit", "extra_charge", "status_update", "question")
MONEY_KINDS = ("refund", "replacement", "credit", "extra_charge")
FAMILY = {"extra_charge": "refund"}      # both are "money back": the two LLM reads may name them differently
MIN_QUOTE_CHARS = 4
MIN_NEW_QUOTE_CHARS = 8                  # a request that a later step adds needs a real phrase
ANSWERED = ("action", "asked", "record", "person")
WAITING = ("open", "approval")
# How staff and the customer read each kind.
LABEL = {"refund": "a refund", "replacement": "a replacement", "credit": "a credit",
         "extra_charge": "a refund of an extra charge", "status_update": "an update", "question": "a question"}


def _norm(text):
    return re.sub(r"[^a-z0-9$]+", " ", str(text or "").lower()).strip()


def quoted(quote, text, at_least=MIN_QUOTE_CHARS):
    q = _norm(quote)
    return len(q) >= at_least and q in _norm(text)


def family(kind):
    return FAMILY.get(kind, kind)


def _new(n, kind, quote, source):
    return {"id": f"Q{n}", "kind": kind, "quote": str(quote or "").strip()[:300], "order_id": "", "reason_code": "",
            "record_id": "", "source": source, "state": "open", "record": None}


def from_first_read(raw, text, wants=()):
    """The checked list. A request with an unknown kind, or a quote that is not in the message, is dropped. If the
    list names no money or fix but the `wants` labels do, the labels fill the gap, so such a request can't be lost."""
    out, seen = [], set()
    for r in raw if isinstance(raw, list) else []:
        if not isinstance(r, dict):
            continue
        kind = str(r.get("kind") or "").strip().lower().replace(" ", "_")
        key = (kind, _norm(r.get("quote")))
        if kind not in KINDS or key in seen or not quoted(r.get("quote"), text):
            continue
        seen.add(key)
        out.append(_new(len(out) + 1, kind, r["quote"], "first read"))
    if not any(r["kind"] in MONEY_KINDS for r in out):
        for w in wants or ():
            if w in ("refund", "replacement", "credit"):
                out.append(_new(len(out) + 1, w, "", "labels"))
    return out


def merge_agent(requests, rows, text):
    """Add what the agent found to the list (changed in place). A row names a listed request by its id, or by its kind.
    A row that fits none is a new request, if its quote is in the message. Nothing is ever removed."""
    used = set()
    for row in rows or []:
        row = row if isinstance(row, dict) else {}
        kind = str(row.get("kind") or "").strip().lower()
        free = [r for r in requests if r["id"] not in used]
        hit = (next((r for r in free if r["id"] == row.get("id") and (not kind or family(r["kind"]) == family(kind))), None)
               or next((r for r in free if r["kind"] == kind), None)
               or next((r for r in free if family(r["kind"]) == family(kind)), None))
        if hit is None:
            known = any(family(r["kind"]) == family(kind) and _norm(r["quote"]) == _norm(row.get("quote")) for r in requests)
            if kind not in KINDS or known or not quoted(row.get("quote"), text, MIN_NEW_QUOTE_CHARS):
                continue
            hit = _new(len(requests) + 1, kind, row["quote"], "agent")
            requests.append(hit)
        used.add(hit["id"])
        if kind in KINDS and kind != hit["kind"]:
            hit["agent_kind"] = kind      # the two reads disagree: a past record can't answer it (record_answer)
        for k in ("order_id", "reason_code", "record_id"):
            hit[k] = str(row.get(k) or "")
    return requests


def settled_duplicates(customer_id):
    """A duplicate-charge claim the records already answer: a refund reversed one of the customer's charges, and no
    charge of theirs is still an open duplicate. Then nobody needs to check anything: the email says what happened."""
    orders = [o["id"] for o in db.q("SELECT id FROM orders WHERE customer_id=?", (customer_id,))]
    if any(db.open_duplicate_charges(o) for o in orders):
        return []
    return db.q("SELECT * FROM customer_transactions WHERE customer_id=? AND reverses IS NOT NULL AND status IN"
                " (?,?,?) ORDER BY created_at", (customer_id, *db.LIVE_MONEY_OUT))


def record_answer(req, customer_id):
    """The money record that already answers this request, checked by TYPE and not by words. An extra charge: a refund
    that reversed a charge, with no second charge still open. An item refund or replacement: the agent must name the
    record, and it must be that kind of money out for the item itself, already approved or paid."""
    if req.get("agent_kind"):
        return None
    if req["kind"] == "extra_charge":
        rows = [s for s in settled_duplicates(customer_id) if not req["order_id"] or s["order_id"] == req["order_id"]]
        return rows[-1] if rows else None
    if req["kind"] in ("refund", "replacement") and req["record_id"]:
        rows = db.q("SELECT * FROM customer_transactions WHERE customer_id=? AND id=? AND kind=? AND reverses IS NULL"
                    " AND status IN ('approved','paid')", (customer_id, req["record_id"], req["kind"]))
        return rows[0] if rows and req["order_id"] in ("", rows[0]["order_id"]) else None
    return None


def _money_state(req, actions):
    """"action" or "approval" when an action does what this request asks; None when none does."""
    states = set()
    for a in actions:
        reversal = bool(a.get("ref"))
        if req["order_id"] and a.get("order_id") and a["order_id"] != req["order_id"]:
            continue
        fits = {"refund": a["kind"] == "refund" and (not reversal or req.get("agent_kind") == "extra_charge"),
                "extra_charge": a["kind"] == "refund" and reversal,
                "replacement": a["kind"] == "replace",
                "credit": a["kind"] == "credit",
                "status_update": a["kind"] in ("refund", "replace", "credit")}.get(req["kind"], False)
        if fits:
            states.add(a["status"])
    return "action" if "executed" in states else "approval" if "pending_approval" in states else None


def _state(req, plan, customer_id, injection):
    done = _money_state(req, plan.actions)
    if done:
        return done, None
    n = plan.notes
    if n.get("need_photo") and req["kind"] in ("refund", "replacement"):
        return "asked", None
    if req["kind"] == "status_update" and (n.get("carrier_status") or n.get("tracking_update")):
        return "action", None
    if any(a["kind"] in ("callback", "escalate") for a in plan.actions):
        return "person", None          # a named person calls the customer and has the whole case
    # An attack message never closes on the strength of a record: only on what code itself did.
    record = None if injection else record_answer(req, customer_id)
    return ("record", record) if record else ("open", None)


def settle(plan, requests, customer_id, injection=False):
    """Give every request its state (computed again each time) and store the list on the plan."""
    for r in requests:
        r["state"], r["record"] = _state(r, plan, customer_id, injection)
    plan.notes["requests"] = requests
    records = {r["record"]["id"]: r["record"] for r in requests if r["record"]}
    if records:
        plan.notes["already_refunded"] = list(records.values())
    return requests


def open_requests(plan):
    return [r for r in (plan.notes.get("requests") or []) if r["state"] == "open"] if plan else []


def all_answered(requests):
    return all(r["state"] in ANSWERED for r in requests)


def staff_line(requests):
    """The requests a person must answer, for the staff case: kind, order, the customer's words."""
    return "; ".join(LABEL[r["kind"]] + (f" on {r['order_id']}" if r["order_id"] else "")
                     + (f" (\"{r['quote'][:120]}\")" if r["quote"] else "") for r in requests)


def add_missed(plan, kind, quote, text):
    """A request that the judge found and nobody listed: it goes on the list as open. Returns it, or None if the list
    already has that kind of request (code has decided it) or the words are not in this message."""
    reqs = plan.notes.setdefault("requests", [])
    if (kind not in KINDS or not quoted(quote, text, MIN_NEW_QUOTE_CHARS)
            or any(family(r["kind"]) == family(kind) for r in reqs)):
        return None
    reqs.append(_new(len(reqs) + 1, kind, quote, "judge"))
    return reqs[-1]


def close_check(event, customer, plan, wm, injection=False):
    """The end of the case, in code: does each request have an answer? Open ones get one staff case, unless the case is
    already with a person."""
    reqs = settle(plan, plan.notes.get("requests") or [], customer["id"], injection)
    if not reqs:
        return
    wm.note("Request check (code)", "; ".join(f"{r['id']} {r['kind']}: {r['state']}" for r in reqs),
            why="the case can close only when each request has an answer")
    left = open_requests(plan)
    if not left or (plan.human_reasons and any(a["kind"] == "case" for a in plan.actions)):
        return
    to_staff(event["id"], customer, plan, left, "No action or record answers this request.")


def to_staff(event_id, customer, plan, requests, summary, priority="normal"):
    """One staff case for all the requests that wait for a person."""
    from . import tools
    what = " and ".join(dict.fromkeys(LABEL[r["kind"]] for r in requests))
    plan.add(tools.create_case(event_id, customer, f"Answer the customer's request: {what}",
                               f"The customer asks for {staff_line(requests)}. {summary}"[:700], priority=priority,
                               team="Customer Care"))
    left = [r for r in requests if r["state"] == "open"]
    if left:
        plan.human_reasons.append(f"request not answered yet: {staff_line(left)}")
