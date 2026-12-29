"""Stage 7: the customer email, built from templates/emails.yaml and the actions ledger.

Every fact in the email (amounts, what was done, who calls, by when) comes from the ledger, so the email can't
say anything that didn't happen. The template only sets the subject, the opening and the closing: what we did
({done}) and what happens next ({next}) are composed here from the ledger and the plan for EVERY template, so a new
mix of actions can't drop one (failure class found in the first live run, 22 Dec 2026: a held email left out a
booked callback because each template wrote its own next step). The one LLM-written sentence (personal_line) passes the output guardrail or is
dropped; the rest of the email still goes out. Standard: docs/communication.md.
"""
import re
from functools import lru_cache

import yaml

from . import customer_requests, database as db
from .settings import ROOT
from .guardrails import check_output

CAUSE_PHRASE = {"late_delivery": "the late delivery", "delayed_shipment": "the delay with your order",
                "damaged_item": "the damaged {item}", "defective_item": "the problem with your {item}",
                "broken_promise": "the promise we didn't keep"}


@lru_cache(maxsize=1)
def templates():
    with open(ROOT / "templates" / "emails.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def choose(plan, held, sentiment):
    """Which template, from the ledger state (spec: Customer communication)."""
    acts = plan.actions if plan else []
    if held:
        return "held_nothing_done"
    if any(a["status"] == "pending_approval" for a in acts):
        return "waiting_approval"
    if plan and plan.human_reasons:
        return "held_next_step"
    if plan and plan.notes.get("need_photo"):
        return "need_photo"
    if plan and (plan.notes.get("callback") or plan.notes.get("tracking_update")):
        return "actions_taken"
    if not acts and plan and plan.notes.get("already_refunded"):
        return "resolved"
    if not acts and sentiment != "negative":
        return "thanks"
    return "resolved"


def credits_line(acts):
    paid = [a for a in acts if a["kind"] == "credit" and a["status"] == "executed"]
    if not paid:
        return ""
    promised = [a for a in paid if a.get("credit_type") == "promised"]
    goodwill = [a for a in paid if a.get("credit_type") != "promised"]
    total = sum(float(a["amount"]) for a in paid)

    def where(a):
        src = a.get("promise_source") or ""
        return f" on your {src.split()[0]}" if src else ""

    if promised and goodwill:
        p, g = promised[0], goodwill[0]
        return (f"We've added ${total:g} to your account: the ${float(p['amount']):g} you were promised{where(p)}, "
                f"which we should have applied earlier, plus ${float(g['amount']):g} for the late delivery.")
    if promised:
        p = promised[0]
        return (f"We've applied the ${float(p['amount']):g} credit you were promised{where(p)}. "
                "We're sorry it wasn't applied earlier.")
    return f"We've added a ${total:g} credit to your account for the late delivery."


def _item(order):
    return (order or {}).get("item", "item").lower()


def _order_of(action, order):
    """The order an action is on, and whether the email must name it: it is not the order of the message."""
    oid = action.get("order_id")
    if not oid or (order and oid == order["id"]):
        return order, False
    return db.get_order(oid) or order, order is not None


def actions_line(acts, order, requests=None, name_items=False):
    out = []
    for a in acts:
        if a["status"] != "executed":
            continue
        about, other = _order_of(a, order)
        item, named = _item(about), f" for your {_item(about)}" if other or name_items else ""
        if a["kind"] == "replace":
            out.append(f"Your replacement {item} will ship by express delivery. We've emailed you a prepaid return "
                       "label: please send the faulty one back once the new one arrives." if a.get("return_label") or
                       "return label" in (a.get("detail") or "") else
                       f"Your replacement {item} will ship by express delivery, and there's no need to return anything.")
        elif a["kind"] == "refund":
            asked = requests is None or any(r["kind"] in ("extra_charge", "refund") for r in requests)
            out.append(("" if asked else "While we checked your order, we found that we charged you twice. ")
                       + f"We've refunded the duplicate charge of ${float(a['amount']):g}{named} to your original payment method."
                       if a.get("ref") else f"We've refunded ${float(a['amount']):g}{named} to your original payment method.")
    return " ".join(out)


def settled_line(plan):
    """A claim the records already answer (failure class 7): say what was refunded and when."""
    done = (plan.notes.get("already_refunded") or []) if plan else []
    if not done:
        return ""
    when = lambda s: str(s["created_at"])[:10]   # noqa: E731
    out = []
    extra = [f"${float(s['amount']):g} on {when(s)}" for s in done if s["reverses"]]
    if extra:
        out.append(f"We checked your payments: the duplicate charge was already refunded ({', '.join(extra)}).")
    out += [f"We checked your order: we already refunded ${float(s['amount']):g} on {when(s)}." if s["kind"] == "refund"
            else f"We checked your order: we already arranged your replacement on {when(s)}."
            for s in done if not s["reverses"]]
    if any(s["kind"] == "refund" for s in done):
        out.append("It can take 5 to 10 business days to show on your statement.")
    return " ".join(out)


REQUEST_PHRASE = {"refund": "your refund request", "replacement": "your replacement request",
                  "credit": "your credit request", "extra_charge": "the extra charge you told us about",
                  "status_update": "the update you asked for", "question": "your question", "other": "your request"}


def open_requests_line(plan):
    """Name each request that has no answer yet, so the customer knows we saw it."""
    names = list(dict.fromkeys(
        REQUEST_PHRASE[r["kind"]] + (f" about your {r['other_item'].lower()}" if r.get("other_item") else "")
        for r in customer_requests.open_requests(plan) if r["state"] == "open"))
    if not names:
        return ""
    what = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    return f"A member of our customer care team is looking into {what} and will reply within one business day."


def taken_back_line(plan):
    """A request that the customer took back while work from before is still open: a person stops it."""
    back = list(dict.fromkeys(REQUEST_PHRASE[r["kind"]] for r in customer_requests.open_requests(plan) if r["state"] == "stop"))
    return (f"You told us that you no longer need {' and '.join(back)}. A member of our customer care team will make sure "
            "that nothing more happens with it.") if back else ""


def risk_lines(plan):
    """One sentence per risk that changed what we did (rules/policy.yaml risks: email)."""
    from .policy import POLICY
    risks = (plan.notes.get("risks") or {}) if plan else {}
    lines = [POLICY.risk(t)["email_records" if records_only else "email"] for t, records_only in risks.items()
             if POLICY.risk(t)]
    return [x for x in lines if x]


def status_line(plan):
    """Latest carrier status for an order still in transit (from the order record)."""
    if plan and plan.parts:
        return " ".join(f"The latest tracking update shows your {item} is {n['carrier_status']}."
                        for item, n in _noted(plan, "carrier_status"))
    st = plan.notes.get("carrier_status") if plan else None
    return f"The latest tracking update shows your parcel is {st}." if st else ""


def _noted(plan, key):
    """The orders of the message that have this note: [(item, notes)]."""
    return [(_item(p["order"]), n) for p in plan.parts if (n := plan.by_order.get(p["order"]["id"], {})).get(key)]


def photo_line(plan, order):
    if plan and plan.parts:
        return " ".join(_ask_photo(n["need_photo"], item) for item, n in _noted(plan, "need_photo"))
    what = plan.notes.get("need_photo") if plan else None
    return _ask_photo(what, _item(order)) if what else ""


def _ask_photo(what, item):
    fix = "refund" if what == "refund" else "replacement"
    return (f"To arrange your {fix}, please reply to this email with a photo of the damaged {item}, and of the packaging "
            f"if you still have it. As soon as we have it, we'll {'process your refund' if fix == 'refund' else 'send your replacement by express delivery'}.")


def _cap(text):
    return text[:1].upper() + text[1:] if text else ""


def _pending_name(plan, a, order):
    about, other = _order_of(a, order)
    named = other or bool(plan.parts)
    if a["kind"] == "refund":
        return f"your refund of ${float(a['amount']):g}" + (f" for your {_item(about)}" if named else "")
    if a["kind"] != "replace":
        return f"a ${float(a['amount']):g} credit"
    notes = plan.by_order.get(a.get("order_id"), {}) if plan.parts else plan.notes
    return ("the express replacement we promised you" if notes.get("promised_replacement") else
            f"your replacement {_item(about)}" if named else "your replacement")


def pending_line(plan, order=None):
    pend = [a for a in plan.actions if a["status"] == "pending_approval"]
    if not pend:
        return ""
    parts = [_pending_name(plan, a, order) for a in pend]
    return _cap(f"{' and '.join(parts)} {'need' if plan.parts and len(parts) > 1 else 'needs'} a quick approval from a senior teammate. We'll email you as soon as it's "
                "decided, within one business day.")


def next_steps(plan, order=None):
    """Everything still to happen, as sentences, in a fixed order. One function for every template, so each
    customer-facing item in the plan appears exactly once whatever the template."""
    if not plan:
        return []
    risks = risk_lines(plan)
    steps = [photo_line(plan, order), pending_line(plan, order)] + risks
    cb = plan.notes.get("callback")
    if cb:
        steps.append(f"A {cb['who']} will call you before {cb['when']} to talk through what went wrong and make "
                     "sure it's put right.")
    if plan.notes.get("tracking_update"):
        parcel = " and your ".join(item for item, _ in _noted(plan, "tracking_update")) or "parcel"
        steps.append(f"We've asked the carrier to trace your {parcel}, and we'll send you a tracking update within "
                     "24 hours.")
    back = taken_back_line(plan)
    if back:
        steps.append(back)
    named = open_requests_line(plan) if plan.human_reasons and not risks else ""
    if named:
        steps.append(named)
    elif plan.human_reasons and not risks and not back and not any(a["status"] == "pending_approval" for a in plan.actions):
        steps.append("A member of our customer care team is reviewing your case and will reply within one "
                     "business day.")
    return [s for s in steps if s]


def mock_personal_line(signals, order):
    """Offline stand-in for the LLM's one sentence."""
    if signals.get("sentiment") == "positive":
        return "We're really glad to hear it went well."
    item = (order or {}).get("item", "item").lower()
    order_of = ["late_delivery", "delayed_shipment", "damaged_item", "defective_item", "broken_promise"]
    causes = [c for c in order_of if c in signals.get("root_causes", [])][:2]
    if not causes:
        return "I'm sorry about your experience, and thank you for telling us."
    return f"I'm sorry about {' and '.join(CAUSE_PHRASE[c].format(item=item) for c in causes)}."


def check_personal(line):
    """The output guardrail on the only LLM text: one sentence, no amounts (amounts come from the ledger),
    no card numbers or banned phrases. Returns (line or '', guard result)."""
    line = re.sub(r"\s+", " ", (line or "").strip())
    m = re.match(r"(.+?[.!?])(\s|$)", line)
    line = (m.group(1) if m else line)[:300]
    guard = check_output(line, set())
    return (line if guard["ok"] else ""), guard


def _about(event, plan):
    """The order or orders in the subject: those with a problem or a request, else the order of the message."""
    ids = [p["order"]["id"] for p in (plan.parts if plan else []) if p["causes"] != ["none"] or p["wants"] != ["acknowledgement"]]
    ids = ids or ([event["order_id"]] if event.get("order_id") else [])
    return f" about order{'s' if len(ids) > 1 else ''} {' and '.join(ids)}" if ids else ""


def build(event, customer, order, plan, held, signals, personal_line=""):
    """Returns (template name, subject, body)."""
    kind = choose(plan, held, signals.get("sentiment"))
    t = templates()[kind]
    acts = plan.actions if plan else []
    nxt = next_steps(plan, order)
    slots = {"first": customer["name"].split()[0],
             "about": _about(event, plan),
             "personal_line": personal_line,
             "done": " ".join(x for x in (credits_line(acts), actions_line(acts, order, plan.notes.get("requests") if plan else None,
                                                       bool(plan and plan.parts)), settled_line(plan),
                                          status_line(plan)) if x),
             "next": ("What happens next: " + " ".join(nxt)) if nxt else "", "outcome_line": ""}
    lines = []
    for raw in t["body"].splitlines():
        line = raw.format(**slots).strip()
        if not line and raw.strip():      # a line made only of empty slots: drop it
            continue
        if line or (lines and lines[-1]):  # keep the template's own blank lines, but never two in a row
            lines.append(line)
    return kind, t["subject"].format(**slots), "\n".join(lines).strip()


def follow_up(customer, outcome_line):
    t = templates()["follow_up"]
    return t["subject"], t["body"].format(first=customer["name"].split()[0], outcome_line=outcome_line).strip()
