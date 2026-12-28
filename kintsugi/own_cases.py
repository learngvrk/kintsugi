"""Use cases a person writes: their own past contacts (call, chat, email) plus the message the customer sends now.

Only test data is written here. The agent reads an own contact exactly as it reads a demo one, and nothing in this
file takes part in a decision. A saved case is an entry of a messages file (docs/live-testing.md), so the console and
`python evals.py --messages live_tests/my_cases.yaml` run the same case.
"""
import re

import yaml

from . import database as db
from .settings import ROOT
from .transcripts import customer_turns

PATH = ROOT / "live_tests" / "my_cases.yaml"   # not in git: a case stays private until its writer shares it
CHANNELS = ("call", "chat", "email")
INTERACTION_FIELDS = {"channel", "days_ago", "summary", "transcript", "order_id"}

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


def add_interaction(customer_id, order_id, item):
    """Add one own contact. The summary, if there is none, is the customer's first words."""
    if errors := interaction_errors(item):
        raise ValueError("; ".join(errors))
    text = "\n".join(ln.rstrip() for ln in str(item["transcript"]).strip().splitlines())
    first = next(t for t in customer_turns({"channel": item["channel"], "transcript": text}) if t)
    return db.add_interaction(customer_id, order_id, item["channel"],
                              (item.get("summary") or "").strip() or first[:120], text, item["days_ago"])


def apply(case):
    """Put a case's contacts in the current database: its own ones replace any earlier own ones of the customer."""
    cid = case["customer_id"]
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
