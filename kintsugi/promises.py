"""Promises an agent made to a customer, as typed records.

A promise has a kind, so the rules never guess it from wording again ("credit" in the text and "$" in the text).
Promises come from two places:
- the promises table (rows the business or Kintsugi recorded, e.g. a callback Kintsugi booked);
- the chat/call/email transcripts, where an agent promised something and nobody wrote it down.

`find_in_transcript` is the offline reader: fixed patterns for the wordings in the seed data. In live mode the
transcript reader (transcripts.py) also asks the LLM, and its promises are checked against the transcript before
they are kept. Either way the record text is built here, in one format, so a promise is recognised as already
recorded (kept, or open) and is never paid twice.
"""
import re
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from typing import Optional

CREDIT = "credit"                                   # "I'll add a $10 credit": pay it
CALLBACK = "callback"                               # "a supervisor will call you within 24 hours"
REPLACEMENT_IF_LATE = "replacement_if_not_delivered"  # "if it hasn't arrived in 3 days, we'll send a replacement"
TEAM_FOLLOW_UP = "team_follow_up"                   # "I'll pass this to our logistics team": becomes a ticket
OTHER = "other"
KINDS = (CREDIT, CALLBACK, REPLACEMENT_IF_LATE, TEAM_FOLLOW_UP, OTHER)


@dataclass
class Promise:
    kind: str
    text: str                       # the record text (promises.promise); one format per kind, see below
    amount: Optional[float] = None  # credit
    due_on: Optional[str] = None    # callback / condition date (ISO)
    team: Optional[str] = None      # team follow-up
    quote: Optional[str] = None     # the agent's own words, when found in a transcript
    source: Optional[str] = None    # "call transcript"; None for a row from the promises table
    id: Optional[int] = None        # promises table id, None if not recorded yet
    order_id: Optional[str] = None  # the order the conversation was about

    def overdue(self, today: date) -> bool:
        return bool(self.due_on) and self.due_on < today.isoformat()

    def due(self, today: date) -> bool:
        """The promised date (or the condition's date) has been reached."""
        return bool(self.due_on) and self.due_on <= today.isoformat()

    def as_dict(self):
        """For the UI and the saved result: the old dict shape ('promise' = text) plus the typed fields."""
        d = asdict(self)
        d["promise"] = d.pop("text")
        return d


# ---------- record text: one format per kind ----------
def credit_text(amount, channel, day):
    return f"Apply ${float(amount):g} credit (promised on {channel}, {day})"


def replacement_text(days, channel, day):
    return f"Express replacement if not delivered within {days} days (promised on {channel}, {day})"


_AMOUNT = re.compile(r"\$(\d+(?:\.\d+)?)")


def kind_of(text):
    """Only for rows written before promises had a kind (older demo databases, seed rows)."""
    low = text.lower()
    if "callback" in low or "call you" in low:
        return CALLBACK
    if "credit" in low and _AMOUNT.search(text):
        return CREDIT
    if low.startswith("express replacement"):
        return REPLACEMENT_IF_LATE
    return OTHER


def from_row(row):
    """A row of the promises table as a Promise."""
    kind = row.get("kind") or kind_of(row["promise"])
    m = _AMOUNT.search(row["promise"])
    return Promise(kind=kind, text=row["promise"], amount=float(m.group(1)) if m and kind == CREDIT else None,
                   due_on=row.get("due_on"), id=row.get("id"))


# ---------- offline transcript patterns (the wordings in the seed data) ----------
CREDIT_RX = re.compile(r"(?:I'll|I will|we'll|we will)\s+(?:add|apply|give you|credit you)\s+(?:a\s+)?"
                       r"\$(\d+(?:\.\d+)?)\s+credit", re.I)
RESHIP_RX = re.compile(r"hasn't arrived\s+(?:in|within)\s+(\d+)\s+days?,?\s+(?:we'll|we will)\s+send\s+(?:you\s+)?"
                       r"a\s+replacement\s+by\s+express", re.I)
TEAM_RX = re.compile(r"[^\n]*\b(?:I'll|I will|we'll|we will)\s+(?:pass|forward|send|ask|let|flag)[^\n]*"
                     r"\b(logistics|warehouse|carrier|quality|billing)\b[^\n]*", re.I)
TEAM_OF = {"logistics": "Logistics", "warehouse": "Logistics", "carrier": "Logistics", "quality": "Quality",
           "billing": "Order to Cash"}


def _line_with(text, start):
    """The whole line around a match, without the speaker label."""
    a, b = text.rfind("\n", 0, start) + 1, text.find("\n", start)
    return re.sub(r"^\s*\w+:\s*", "", text[a:b if b >= 0 else None].strip())


def find_in_transcript(h):
    """Promises in one interaction (a row of the interactions table) by fixed patterns."""
    text = h.get("transcript") or ""
    channel, day = h["channel"], h["created_at"][:10]
    src, oid = f"{channel} transcript", h.get("order_id")
    found = []
    for m in CREDIT_RX.finditer(text):
        amt = float(m.group(1))
        found.append(Promise(CREDIT, credit_text(amt, channel, day), amount=amt, quote=_line_with(text, m.start()),
                             source=src, order_id=oid))
    flat = " ".join(text.split())
    for m in RESHIP_RX.finditer(flat):
        days = int(m.group(1))
        due = (date.fromisoformat(day) + timedelta(days=days)).isoformat()
        found.append(Promise(REPLACEMENT_IF_LATE, replacement_text(days, channel, day), due_on=due,
                             quote=m.group(0), source=src, order_id=oid))
    for m in TEAM_RX.finditer(text):
        line = re.sub(r"^\s*\w+:\s*", "", m.group(0).strip())
        found.append(Promise(TEAM_FOLLOW_UP, f"Follow-up by {TEAM_OF[m.group(1).lower()]} ({channel}, {day})",
                             team=TEAM_OF[m.group(1).lower()], quote=line, source=src, order_id=oid))
    return found


def unrecorded(found, recorded_texts, order_id=None):
    """Transcript promises that still need acting on: not already in the promises table (kept or open), and a
    conditional replacement only for the order in this case. Team follow-ups are routed as tickets, not here."""
    out, seen = [], set()
    for p in found:
        if p.kind == TEAM_FOLLOW_UP or p.text in recorded_texts or p.text in seen:
            continue
        if p.kind == REPLACEMENT_IF_LATE and p.order_id != order_id:
            continue
        seen.add(p.text)
        out.append(p)
    return out
