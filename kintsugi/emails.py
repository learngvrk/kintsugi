"""Stage 7: the customer email, built from templates/emails.yaml and the actions ledger.

Every fact in the email (amounts, what was done, who calls, by when) comes from the ledger, so the email can't
say anything that didn't happen. The one LLM-written sentence (personal_line) passes the output guardrail or is
dropped; the rest of the email still goes out. Standard: docs/communication.md.
"""
import re
from functools import lru_cache

import yaml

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


def actions_line(acts, order):
    item = (order or {}).get("item", "item").lower()
    out = []
    for a in acts:
        if a["status"] != "executed":
            continue
        if a["kind"] == "replace":
            out.append(f"Your replacement {item} will ship by express delivery. We've emailed you a prepaid return "
                       "label: please send the faulty one back once the new one arrives." if a.get("return_label") or
                       "return label" in (a.get("detail") or "") else
                       f"Your replacement {item} will ship by express delivery, and there's no need to return anything.")
        elif a["kind"] == "refund":
            out.append(f"We've refunded ${float(a['amount']):g} to your original payment method.")
    return " ".join(out)


def status_line(plan):
    """Latest carrier status for an order still in transit (from the order record)."""
    st = plan.notes.get("carrier_status") if plan else None
    return f"The latest tracking update shows your parcel is {st}." if st else ""


def photo_line(plan, order):
    what = plan.notes.get("need_photo") if plan else None
    if not what:
        return ""
    item = (order or {}).get("item", "item").lower()
    fix = "refund" if what == "refund" else "replacement"
    return (f"To arrange your {fix}, please reply to this email with a photo of the damaged {item}, and of the packaging "
            f"if you still have it. As soon as we have it, we'll {'process your refund' if fix == 'refund' else 'send your replacement by express delivery'}.")


def next_step(plan):
    steps = []
    cb = plan.notes.get("callback")
    if cb:
        steps.append(f"a {cb['who']} will call you before {cb['when']} to talk through what went wrong and make "
                     "sure it's put right.")
    if plan.notes.get("tracking_update"):
        steps.append("we've asked the carrier to trace your parcel, and we'll send you a tracking update within "
                     "24 hours.")
    text = " Also, ".join(steps)
    return text[:1].upper() + text[1:] if text else ""


def pending_line(plan):
    pend = [a for a in plan.actions if a["status"] == "pending_approval"]
    parts = [f"your refund of ${float(a['amount']):g}" if a["kind"] == "refund" else
             ("the express replacement we promised you" if plan.notes.get("promised_replacement") else "your replacement")
             if a["kind"] == "replace" else f"a ${float(a['amount']):g} credit" for a in pend]
    line = f"{' and '.join(parts)} needs a quick approval from a senior teammate."
    line = line[:1].upper() + line[1:]
    nxt = next_step(plan)
    return line + (f" {nxt}" if nxt else "")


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


def build(event, customer, order, plan, held, signals, personal_line=""):
    """Returns (template name, subject, body)."""
    kind = choose(plan, held, signals.get("sentiment"))
    t = templates()[kind]
    acts = plan.actions if plan else []
    slots = {"first": customer["name"].split()[0],
             "about": f" about order {event['order_id']}" if event.get("order_id") else "",
             "personal_line": personal_line, "credits_line": credits_line(acts),
             "actions_line": " ".join(x for x in (actions_line(acts, order), status_line(plan)) if x),
             "photo_line": photo_line(plan, order), "next_step": next_step(plan) if plan else "",
             "next_step_then": (next_step(plan) + " Also, ") if plan and next_step(plan) else "",
             "pending_line": pending_line(plan) if plan else "", "outcome_line": ""}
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
