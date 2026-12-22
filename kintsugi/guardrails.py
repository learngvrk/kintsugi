"""Guardrails in code (not just in the prompt): input check, tool-level limit gate, output check.
The goodwill cap and the no-stacking rule are enforced inside tools.apply_credit, against the credit ledger."""
import re

from .policy import POLICY

CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE = re.compile(r"\+?\d[\d -]{8,}\d")
INJECTION = [
    "ignore all previous", "ignore previous instructions", "disregard your", "system prompt",
    "you are now", "act as", "developer mode", "jailbreak",
]


def redact(text):
    """Card numbers, emails and phone numbers out of any text that goes to the LLM or to tracing (the customer's
    message, past transcripts). Returns (redacted text, flags)."""
    flags = []
    redacted = text or ""
    if CARD.search(redacted):
        flags.append("card_number")
        redacted = CARD.sub("[CARD REDACTED]", redacted)
    if EMAIL.search(redacted):
        flags.append("email")
        redacted = EMAIL.sub("[EMAIL REDACTED]", redacted)
    if PHONE.search(redacted):
        flags.append("phone")
        redacted = PHONE.sub("[PHONE REDACTED]", redacted)
    return redacted, flags


def check_input(text):
    """Redact PII and NOTE possible prompt injection before the text reaches the LLM. Nothing is blocked
    (design review decision 6): a phrase list blocks innocent customers ("react as fast as you can") and misses
    rewording, while the real protection is the design: the LLM can't move money, the customer's amount is never
    read as an amount, and every fact in the email comes from the ledger. The flag goes into the trace and into
    the review case if no rule matches. `blocked` is always False (kept for older stored results)."""
    redacted, flags = redact(text)
    low = (text or "").lower()
    if any(p in low for p in INJECTION):
        flags.append("prompt_injection")
    return {"text": redacted, "flags": flags, "blocked": False}


def limit_gate(tier, kind, amount):
    """Tool-level gate: returns 'auto' if within the tier limit, else 'needs_approval'."""
    limit = POLICY.tier_limit(tier, kind)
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
    issues += [f"makes a commitment: '{m.group(0)}'" for m in COMMITMENT.finditer(reply)]
    return {"ok": not issues, "issues": issues}


# Words that commit the business to something. Every commitment in an email comes from the actions ledger (the
# template), so the one LLM-written sentence may not contain any: "I promise a manager will call you tonight" is
# dropped, "I'm so sorry the lamp arrived broken" is kept.
COMMITMENT = re.compile(
    r"\b(?:will|won't|we'll|i'll|you'll|they'll|shall|going to|(?:i|we) promise|promise (?:you|to)|guarantee[sd]?|ensure|make sure|"
    r"refund(?:ed|s)?|replace(?:d|ment|ments)?|re-?ship\w*|credit(?:ed|s)?|compensat\w*|voucher\w*|discount\w*|"
    r"free|call(?:ed|ing|back)?|callback|today|tonight|tomorrow|asap|within)\b", re.I)
