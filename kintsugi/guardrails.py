"""Guardrails in code (not just in the prompt): input check, tool-level limit gate, output check.
The goodwill cap and the no-stacking rule are enforced inside tools.apply_credit, against the credit ledger."""
import re

from .config import TIER_LIMITS

CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE = re.compile(r"\+?\d[\d -]{8,}\d")
INJECTION = [
    "ignore all previous", "ignore previous instructions", "disregard your", "system prompt",
    "you are now", "act as", "developer mode", "jailbreak",
]


def check_input(text):
    """Redact PII and flag prompt-injection attempts before the text reaches the LLM."""
    flags = []
    redacted = text
    if CARD.search(redacted):
        flags.append("card_number")
        redacted = CARD.sub("[CARD REDACTED]", redacted)
    if EMAIL.search(redacted):
        flags.append("email")
        redacted = EMAIL.sub("[EMAIL REDACTED]", redacted)
    if PHONE.search(redacted):
        flags.append("phone")
        redacted = PHONE.sub("[PHONE REDACTED]", redacted)
    low = text.lower()
    injection = any(p in low for p in INJECTION)
    if injection:
        flags.append("prompt_injection")
    return {"text": redacted, "flags": flags, "blocked": injection}


def limit_gate(tier, kind, amount):
    """Tool-level gate: returns 'auto' if within the tier limit, else 'needs_approval'."""
    limit = TIER_LIMITS.get(tier, TIER_LIMITS["Bronze"]).get(kind)
    if limit is None or amount is None:
        return "auto", None
    return ("auto" if amount <= limit else "needs_approval"), limit


def goodwill_profiles(customer, scope):
    """Whose goodwill credits count toward the cap: this profile only ("profile", the business-account policy)
    or every profile on the account ("account")."""
    from . import database as db
    if scope == "profile":
        return [customer["id"]]
    return db.account_profiles(customer.get("account_id") or db.account_of(customer["id"]))


def check_output(reply, approved_amounts):
    """Block replies that leak PII or promise money that was not actually executed."""
    issues = []
    if CARD.search(reply):
        issues.append("reply contains a card number")
    for m in re.findall(r"\$(\d+(?:\.\d+)?)", reply):
        if float(m) not in approved_amounts:
            issues.append(f"reply promises ${m} that was not executed")
    banned = ["guarantee", "lawsuit", "our fault entirely"]
    issues += [f"banned phrase: {b}" for b in banned if b in reply.lower()]
    return {"ok": not issues, "issues": issues}
