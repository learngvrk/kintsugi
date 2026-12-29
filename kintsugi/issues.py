"""The issue list: which problem and which request belong to which order (docs/design/issues.md).

    first read (LLM): order, cause, the customer's words  ->  code checks each field and sets the status  ->  trace

The list decides which order each rule acts on: kintsugi/per_order.py makes one run of the order rules for each order.

- An issue whose words are not in the message is dropped. Its requests are not: they stay on the request list.
- The order must be one of this customer's. If it is not clear, it stays empty.
- `status` is set by code: "verified" when a record proves the cause, else "customer_reported". The LLM gives no
  confidence number, because its own confidence is not proof.
- Each request is on one issue. A request with no problem ("cancel my order") gets an issue with the cause "none".
"""
from . import tools
from .customer_requests import quoted
from .promises import CALLBACK, CREDIT, REPLACEMENT_IF_LATE

VERIFIED, REPORTED = "verified", "customer_reported"


def _status(cause, order, facts, orders_with_damage, photo, promises, today):
    """Does a record prove this cause? The proofs are those of docs/design/authority.md."""
    if cause == "none":
        return ""
    late = bool(facts) and (facts.get("days_late") or 0) > 0
    proven = {
        "late_delivery": late and facts["delivered"],
        "delayed_shipment": late and not facts["delivered"],
        # A photo belongs to the message. It proves damage only when one order is damaged.
        "damaged_item": bool(order) and (order["status"] == "delivered_damaged" or photo and orders_with_damage == 1),
        "broken_promise": any(p.kind == CREDIT or p.kind == CALLBACK and p.overdue(today)
                              or p.kind == REPLACEMENT_IF_LATE and p.due(today) for p in promises),
    }.get(cause, False)
    return VERIFIED if proven else REPORTED


def _place(q, issues, linked, mine):
    """The order of a request that did not name one (in place). A request from the `wants` labels only has the order of
    the message, which is a guess: the problems in the list know better."""
    real = {i["order_id"] for i in issues if i["cause"] != "none"}
    if q["source"] == "labels" and real and q["order_id"] not in real:
        q["order_id"] = real.pop() if len(real) == 1 else ""
    elif not q["order_id"] and linked and linked["order_id"]:
        q["order_id"] = linked["order_id"]
    else:
        return
    q["other_item"] = mine[q["order_id"]]["item"] if q["order_id"] else ""


def build(raw, requests, text, orders, today, photo=False, promises=()):
    """The checked list. `raw` = the LLM's issues, `requests` = the checked request list. Returns (issues, dropped)."""
    from .workflow import normalize_causes, reconcile_with_order      # workflow imports the request list too
    mine = {o["id"]: o for o in orders or ()}
    only = next(iter(mine)) if len(mine) == 1 else ""
    issues, dropped, number, known = [], [], {}, {}        # number: the LLM's issue number -> our issue

    def facts(oid):
        if oid not in known:
            known[oid] = tools.get_order_details(mine.get(oid), today)
        return known[oid]

    def add(order_id, cause, quote):
        found = next((i for i in issues if (i["order_id"], i["cause"]) == (order_id, cause)), None)
        if found is None:
            found = {"id": f"I{len(issues) + 1}", "order_id": order_id, "cause": cause, "status": "", "quote": quote,
                     "requests": []}
            issues.append(found)
        return found

    for n, r in enumerate(raw if isinstance(raw, list) else [], 1):
        if not isinstance(r, dict):
            continue
        quote = str(r.get("quote") or "").strip()[:300]
        if not quoted(quote, text):
            dropped.append({"cause": str(r.get("cause") or ""), "quote": quote, "why": "words not found in the message"})
            continue
        oid = str(r.get("order_id") or "")
        oid = oid if oid in mine else only
        cause = normalize_causes([r.get("cause") or "none"])[0]
        cause = reconcile_with_order([cause], facts(oid))[0][0]
        number[str(n)] = add(oid, cause, quote)

    for q in requests:
        issue = number.get(str(q.get("issue")))
        _place(q, issues, issue, mine)
        if issue is None or q["order_id"] and issue["order_id"] != q["order_id"]:      # no link, or a link to another order
            here = [i for i in issues if i["order_id"] == q["order_id"]]
            issue = here[0] if len(here) == 1 else add(q["order_id"], "none", q["quote"])
        issue["requests"].append(q["id"])

    damaged = len({i["order_id"] for i in issues if i["cause"] == "damaged_item"})
    for i in issues:
        i["status"] = _status(i["cause"], mine.get(i["order_id"]), facts(i["order_id"]), damaged, photo, promises, today)
    return issues, dropped


def line(issues, requests):
    """The list in one line, for the trace."""
    by_id = {q["id"]: q for q in requests}
    ask = lambda q: f"{q['id']} {q['kind']}" + (" (withdrawn)" if q.get("withdrawn") else "")   # noqa: E731
    return "; ".join(f"{i['id']} {i['cause']} on {i['order_id'] or 'no clear order'}"
                     + (f" ({i['status'].replace('_', ' ')})" if i["status"] else "")
                     + (": " + ", ".join(ask(by_id[q]) for q in i["requests"]) if i["requests"] else "")
                     for i in issues) or "none"
