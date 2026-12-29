"""One run of the order rules for each order in the message (docs/design/issues.md, step 3).

    issue list + request list  ->  split()  ->  one part per order: its causes and its wants
    decision table: case rows once, order rows (`scope: order`) once per part, case rows once

- A message about one order has no parts: the rules read the flat labels, exactly as before the issue list.
- The order of the message always gets a part. Another order gets one when a problem or a money request is on it.
- An issue or request with no clear order gets no part: it stays open and goes to staff or to the agent.
- A message that came in without an order has no parts either: the agent finds the order, as before.
- A request that the customer takes back never starts an action.
"""
from dataclasses import replace

from . import clock, database as db, promises as pr, tools

ITEM_WANTS = ("refund", "replacement")
WANTS = ITEM_WANTS + ("credit",)
MONEY = WANTS + ("extra_charge",)
ITEM_CAUSES = ("damaged_item", "defective_item")
UNCLEAR = "it is not clear which order the customer's request is about"
ONE_PHOTO = "one photo came with {n} damaged orders, so it can't prove each of them"


def _dedupe(items):
    return list(dict.fromkeys(items))


def without_withdrawn(causes, order_id, requests):
    """The customer takes back the refund or replacement for this order and asks for nothing else on it: then a damaged
    or defective item starts no refund or replacement either."""
    asks = [r for r in requests if r["order_id"] == (order_id or "") and r["kind"] in WANTS]
    if any(r.get("withdrawn") and r["kind"] in ITEM_WANTS for r in asks) and all(r.get("withdrawn") for r in asks):
        return [c for c in causes if c not in ITEM_CAUSES] or ["none"]
    return list(causes)


def active_wants(wants, requests):
    """The flat `wants` labels without the kinds that the customer only takes back."""
    active = {r["kind"] for r in requests if not r.get("withdrawn")}
    gone = {r["kind"] for r in requests if r.get("withdrawn")} - active
    return [w for w in wants if w not in gone] or ["nothing"]


def split(issues, requests, case_order):
    """The parts [{order_id, causes, wants}], or None when the message is about one order only, or came in without one."""
    if not case_order:
        return None
    real = [i for i in issues or () if i["cause"] != "none"]
    asks = [r for r in requests or () if not r.get("withdrawn") and r["kind"] in MONEY]
    named = _dedupe([i["order_id"] for i in real] + [r["order_id"] for r in asks if r["order_id"]])
    if all(o == case_order for o in named):
        return None
    parts = []
    for oid in _dedupe([case_order] + named):
        if not oid:
            continue
        causes = _dedupe(i["cause"] for i in real if i["order_id"] == oid) or ["none"]
        wants = _dedupe(r["kind"] for r in asks if r["order_id"] == oid and r["kind"] in WANTS)
        parts.append({"order_id": oid, "causes": without_withdrawn(causes, oid, requests),
                      "wants": wants or ["acknowledgement"]})
    return parts


def named_orders(issues, requests, case_order):
    """Every order in the message, the order of the message first: a money hold is on each of them."""
    ids = [case_order] + [x["order_id"] for x in [*(issues or ()), *(requests or ())]]
    return _dedupe(i for i in ids if i)


def photo_proves(photo, issues, actions=()):
    """One photo proves the damage of one order. With two or more damaged orders, staff decide (decision 2)."""
    damaged = ({i["order_id"] for i in issues or () if i["cause"] == "damaged_item"}
               | {a.get("order_id") for a in actions if a.get("reason_code") == "damaged"}) - {"", None}
    return bool(photo) and len(damaged) < 2


def all_causes(flat, issues):
    """The causes of the full message for the case rows, the tickets and the memory. The issue list has the delivery
    causes right for each order; the flat labels know only the order of the message."""
    found = [i["cause"] for i in issues if i["cause"] != "none"]
    rest = [c for c in flat if c not in ("late_delivery", "delayed_shipment", "none")] if found else flat
    return _dedupe(found + list(rest)) or ["none"]


def _staff_reason(part, parts, run):
    """Why staff must approve a refund or replacement on this order, whatever the amount."""
    if any(r["kind"] in ITEM_WANTS and not r["order_id"] and not r.get("withdrawn") for r in run.ctx.get("requests") or ()):
        return UNCLEAR
    damaged = sum("damaged_item" in p["causes"] for p in parts)
    if run.event.get("photo") and damaged > 1 and "damaged_item" in part["causes"]:
        return ONE_PHOTO.format(n=damaged)
    return ""


def runs(run):
    """The runs for the order rows. They share the plan, so the limit, the email and the lane see everything."""
    parts = run.ctx.get("parts")
    if not parts:
        return [run]
    out = []
    for p in parts:
        order = db.get_order(p["order_id"])
        details = tools.get_order_details(order, clock.today())
        duplicates = db.open_duplicate_charges(order["id"])
        if run.order and order["id"] == run.order["id"]:
            promises = run.facts.promises
        else:      # a conditional replacement belongs to one order; credits and callbacks belong to the case rows
            promises = [q for q in pr.unrecorded(run.ctx.get("found_promises") or [], run.ctx.get("recorded_promises") or (),
                                                 order["id"]) if q.kind == pr.REPLACEMENT_IF_LATE]
        facts = replace(run.facts, order_id=order["id"], order_amount=float(order["amount"]),
                        delivered=details["delivered"], days_late=details["days_late"], fragile=details["fragile"],
                        carrier_status=details["carrier_status"], causes=tuple(p["causes"]), wants=tuple(p["wants"]),
                        promises=list(promises), duplicate_charges=tuple(c["id"] for c in duplicates))
        ctx = {**run.ctx, "order": order, "order_facts": details, "duplicate_charges": duplicates}
        one = replace(run, ctx=ctx, facts=facts, causes=set(p["causes"]), own_order=True,
                      staff_reason=_staff_reason(p, parts, run))
        run.plan.parts.append({"order": order, "facts": details, "causes": p["causes"], "wants": p["wants"]})
        out.append(one)
    return out
