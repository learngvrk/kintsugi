"""Use cases a person writes: their own customers, orders and past contacts (call, chat, email), plus the message the
customer sends now.

Only test data is written here. The agent reads an own record exactly as it reads a demo one, and nothing in this
file takes part in a decision. A saved case is an entry of a messages file (docs/live-testing.md), so the console and
`python evals.py --messages live_tests/my_cases.yaml` run the same case.
"""
import re

import yaml

from . import database as db
from .policy import POLICY
from .settings import ROOT
from .transcripts import customer_turns

PATH = ROOT / "live_tests" / "my_cases.yaml"   # not in git: a case stays private until its writer shares it
CHANNELS = ("call", "chat", "email")
INTERACTION_FIELDS = {"channel", "days_ago", "summary", "transcript", "order_id"}
CUSTOMER_FIELDS = {"name", "tier", "lifetime_spend"}
ORDER_FIELDS = {"id", "item", "amount", "ordered_days_ago", "promised_days_ago", "delivered_days_ago", "damaged",
                "charged_twice", "carrier_status"}

TEMPLATES = {
    "call": "Agent: Thanks for calling customer service. How can I help?\nCustomer: \nAgent: \nCustomer: ",
    "chat": "Customer: \nAgent: \nCustomer: ",
    "email": "From: {name}\nSubject: \n\nHello,\n\n\n---\n\nFrom: Customer Service (Alex)\nSubject: RE: \n\nHi,\n\n",
}
HEADER = "# Your own use cases, saved from the console (Customer side, Custom message). This file is not in git.\n" \
         "# Fields: live_tests/messages.yaml. Run: python evals.py --messages live_tests/my_cases.yaml\n\n"


def interaction_errors(item):
    """Problems that would make Kintsugi misread the contact. An empty list means that it is good."""
    if not isinstance(item, dict):
        return ["an interaction must have the fields channel, days_ago and transcript"]
    errors = []
    if unknown := set(item) - INTERACTION_FIELDS:
        errors.append(f"unknown field(s) {sorted(unknown)}")
    channel, days = item.get("channel"), item.get("days_ago")
    text = str(item.get("transcript") or "").strip()
    if channel not in CHANNELS:
        errors.append("channel must be call, chat or email")
    if type(days) is not int or not 0 <= days <= 365:
        errors.append("days_ago must be a whole number from 0 to 365")
    if not text:
        return errors + ["transcript is empty"]
    if channel in ("call", "chat"):
        for ln in text.splitlines():
            if ln.strip() and not re.match(r"\s*(customer|agent):", ln, re.I):
                errors.append(f"each line must start with 'Customer:' or 'Agent:'. Check this line: '{ln.strip()[:60]}'")
                break
    if channel in CHANNELS and not any(customer_turns({"channel": channel, "transcript": text})):
        errors.append("the customer says nothing in this transcript")
    return errors


def _is_number(v):
    return type(v) in (int, float) and v == v and abs(v) != float("inf")


def customer_errors(c):
    if not isinstance(c, dict):
        return ["new_customer must have the fields name and tier"]
    errors = [f"unknown field(s) {sorted(x)}"] if (x := set(c) - CUSTOMER_FIELDS) else []
    if not str(c.get("name") or "").strip():
        errors.append("the customer needs a name")
    if c.get("tier") not in POLICY.tier_limits:
        errors.append(f"tier must be one of {', '.join(POLICY.tier_limits)}")
    if not _is_number(c.get("lifetime_spend", 0)) or c.get("lifetime_spend", 0) < 0:
        errors.append("lifetime_spend must be 0 or more")
    return errors


def order_errors(o):
    """Problems that would give an impossible order record."""
    if not isinstance(o, dict):
        return ["an order must have the fields id, item, amount, ordered_days_ago and promised_days_ago"]
    errors = [f"unknown field(s) {sorted(x)}"] if (x := set(o) - ORDER_FIELDS) else []
    if not str(o.get("id") or "").strip() or o.get("id") in db.DEMO_ORDERS:
        errors.append("the order needs an id that no demo order uses")
    if not str(o.get("item") or "").strip():
        errors.append("the order needs an item")
    if not _is_number(o.get("amount")) or o["amount"] <= 0:
        errors.append("the price must be more than 0")
    ordered, promised, delivered = (o.get(k) for k in ("ordered_days_ago", "promised_days_ago", "delivered_days_ago"))
    if type(ordered) is not int or type(promised) is not int or type(delivered) not in (int, type(None)):
        return errors + ["the dates must be whole numbers of days before today"]
    if ordered < 0:
        errors.append("the order date can't be in the future")
    if promised > ordered:
        errors.append("the promised date can't be before the order date")
    if delivered is not None and not 0 <= delivered <= ordered:
        errors.append("the delivery date must be between the order date and today")
    if o.get("damaged") and delivered is None:
        errors.append("an order that is not delivered can't be damaged on arrival")
    return errors


def _next_free(prefix, start, used):
    return next(i for i in (f"{prefix}{n}" for n in range(start, start + len(used) + 1)) if i not in used)


def next_customer_id():
    """Free in the database and in the saved cases, so a saved case never takes over another customer."""
    return _next_free("C", 101, {c["id"] for c in db.q("SELECT id FROM customers")}
                      | {c.get("customer_id") for c in load()})


def next_order_id():
    return _next_free("O", 2001, {o["id"] for o in db.q("SELECT id FROM orders")}
                      | {o.get("id") for c in load() for o in c.get("new_orders") or []})


def put_customer(cid, c):
    if cid in db.DEMO_CUSTOMERS:
        raise ValueError(f"{cid} is a demo customer")
    if errors := customer_errors(c):
        raise ValueError("; ".join(errors))
    name = " ".join(c["name"].split())
    user = re.sub(r"[^a-z0-9]+", ".", name.lower()).strip(".") or cid.lower()
    db.put_customer(cid, name, f"{user}@example.com", c["tier"], float(c.get("lifetime_spend", 0)))


def put_order(customer_id, o):
    if errors := order_errors(o):
        raise ValueError("; ".join(errors))
    db.put_order(customer_id, {**o, "item": o["item"].strip(), "amount": float(o["amount"])})


def own_customer(cid):
    """The own customer as an entry for a messages file, or None for a demo customer."""
    c = None if cid in db.DEMO_CUSTOMERS else db.get_customer(cid)
    return c and {k: c[k] for k in ("name", "tier", "lifetime_spend")}


def own_orders(cid):
    out = []
    for o in db.own_orders(cid):
        delivered = o["delivered_on"] and db.days_since(o["delivered_on"])
        charges = db.q("SELECT id FROM payments WHERE order_id=? AND kind='charge'", (o["id"],))
        out.append({"id": o["id"], "item": o["item"], "amount": o["amount"],
                    "ordered_days_ago": db.days_since(o["ordered_on"]),
                    "promised_days_ago": db.days_since(o["promised_on"]), "delivered_days_ago": delivered,
                    "damaged": o["status"] == "delivered_damaged", "charged_twice": len(charges) > 1,
                    "carrier_status": o["carrier_status"]})
    return out


def add_interaction(customer_id, order_id, item):
    """Add one own contact. The summary, if there is none, is the customer's first words."""
    if errors := interaction_errors(item):
        raise ValueError("; ".join(errors))
    text = "\n".join(ln.rstrip() for ln in str(item["transcript"]).strip().splitlines())
    first = next(t for t in customer_turns({"channel": item["channel"], "transcript": text}) if t)
    return db.add_interaction(customer_id, order_id, item["channel"],
                              (item.get("summary") or "").strip() or first[:120], text, item["days_ago"])


def apply(case):
    """Put a case's customer, orders and contacts in the current database. They replace any earlier own orders and
    contacts of that customer."""
    cid = case["customer_id"]
    if case.get("new_customer"):
        put_customer(cid, case["new_customer"])
    db.delete_own_orders(cid)
    for o in case.get("new_orders") or []:
        put_order(cid, o)
    db.delete_own_interactions(cid)
    db.show_demo_interactions(cid, case.get("demo_contacts", True))
    for item in case.get("interactions") or []:
        add_interaction(cid, item.get("order_id", case.get("order_id")), item)


def own_interactions(customer_id):
    """The customer's own-written contacts in the database, oldest first, as entries for a messages file."""
    rows = [h for h in reversed(db.get_interactions(customer_id)) if h["source"] == "own"]
    return [{"channel": h["channel"], "days_ago": db.days_since(h["created_at"]), "order_id": h["order_id"],
             "summary": h["summary"], "transcript": h["transcript"]} for h in rows]


def load(path=None):
    path = path or PATH
    return (yaml.safe_load(path.read_text(encoding="utf-8")) or []) if path.exists() else []


def next_id(cases):
    used = {str(c.get("id")) for c in cases}
    return next(i for i in (f"MY-{n:02d}" for n in range(1, len(used) + 2)) if i not in used)


class _Dumper(yaml.SafeDumper):
    """Writes a transcript as a block of lines, so a person can read and edit it."""


_Dumper.add_representer(str, lambda d, s: d.represent_scalar(
    "tag:yaml.org,2002:str", s, style="|" if "\n" in s else None))


def save(case, path=None):
    """Save one case. A case with the same id is replaced. Returns True if one was replaced."""
    path = path or PATH
    cases = load(path)
    kept = [c for c in cases if c.get("id") != case["id"]]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(HEADER + yaml.dump(kept + [case], Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=110),
                    encoding="utf-8")
    return len(kept) < len(cases)
