"""Reading a past chat, call or email: how frustrated the customer was, and what the agent promised.

Why not one sentiment score for the whole conversation: most conversations open and close politely ("Hi",
"Thanks, bye"), and the agent's lines are polite by design. An average over everything hides the angry middle.
So the reader looks at the CUSTOMER's turns only and keeps:
- peak: the highest frustration in any one customer turn (none | mild | high), with that turn as the quote;
- arc: frustration at the first customer turn, the peak, and the last customer turn ("none -> high -> none" is a
  conversation that ended politely, not one that ended well).

Mock: a small word list, scored turn by turn. Live: the LLM reads the transcript and answers in JSON; code then
checks it: labels only from the fixed list, the quote must be words the customer really wrote, credit amounts must
appear in the agent's quoted words. Anything that fails a check is dropped and noted, never guessed.
"""
import copy
import json
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache
from typing import List, Optional

from .settings import SETTINGS
from .tracing import traceable
from .guardrails import redact
from .promises import CREDIT, REPLACEMENT_IF_LATE, Promise, credit_text, find_in_transcript, replacement_text

LEVELS = ("none", "mild", "high")

# Words that show frustration in ONE customer turn (regex, word boundaries: "late" must not match "later").
# High = anger, distrust, being let down; mild = annoyance.
HIGH = re.compile(r"\b(ridiculous|nobody told|nobody has|why has nobody|nothing happened|no one called|"
                  r"make sure it actually happens|whole point|gone this badly|lost confidence|unacceptable|fed up|"
                  r"furious|angry|worst|three times|third time|never again|what the last person said|waste of|"
                  r"disgusted|not good enough)\b", re.I)
MILD = re.compile(r"\b(annoying|disappointed|frustrat\w*|really need|not happy|still not|still hasn't|late|"
                  r"second time|i expect|again)\b", re.I)


@dataclass
class Reading:
    channel: str
    created_at: str
    order_id: Optional[str]
    peak: str = "none"
    quote: Optional[str] = None          # the customer turn at the peak (exact words)
    arc: tuple = ("none", "none", "none")  # first customer turn, peak, last customer turn
    promises: List[Promise] = field(default_factory=list)
    dropped: List[str] = field(default_factory=list)   # LLM output that failed a check, with why

    @property
    def label(self):
        return f"{self.channel}, {self.created_at[:10]}"

    def as_dict(self):
        return {"channel": self.channel, "created_at": self.created_at, "order_id": self.order_id, "peak": self.peak,
                "quote": self.quote, "arc": list(self.arc), "promises": [p.as_dict() for p in self.promises],
                "dropped": self.dropped}


def customer_turns(h):
    """The customer's own words, turn by turn. Chats and calls: lines starting 'Customer:'. Emails: the blocks
    (separated by ---) that are not from Customer Service, without their From/Subject lines and sign-off name."""
    text = h.get("transcript") or ""
    if h.get("channel") == "email" or text.lstrip().startswith("From:"):
        turns = []
        for block in re.split(r"\n-{3,}\n", text):
            if re.search(r"^From:\s*Customer Service", block, re.M):
                continue
            body = [ln.strip() for ln in block.splitlines()
                    if ln.strip() and not re.match(r"^(From|Subject):", ln.strip())]
            if body:
                turns.append(" ".join(body))
        return turns
    return [ln.split(":", 1)[1].strip() for ln in text.splitlines() if ln.strip().lower().startswith("customer:")]


def level_of(turn):
    if HIGH.search(turn):
        return "high"
    if MILD.search(turn):
        return "mild"
    return "none"


def _rank(level):
    return LEVELS.index(level)


def _mock_read(h):
    turns = customer_turns(h)
    r = Reading(h["channel"], h["created_at"], h.get("order_id"), promises=find_in_transcript(h))
    if not turns:
        return r
    levels = [level_of(t) for t in turns]
    i = max(range(len(turns)), key=lambda k: (_rank(levels[k]), -k))     # highest level, earliest turn
    r.peak, r.arc = levels[i], (levels[0], levels[i], levels[-1])
    r.quote = turns[i] if levels[i] != "none" else None
    return r


def _norm(text):
    return " ".join((text or "").lower().split())


def check_llm_reading(h, data):
    """Code checks on the LLM's answer. Returns a Reading built only from what passed."""
    r = Reading(h["channel"], h["created_at"], h.get("order_id"))
    said = _norm(" ".join(customer_turns(h)))
    whole = _norm(h.get("transcript"))
    arc = []
    for key in ("start", "peak", "end"):
        v = str(data.get(key) or "none").lower()
        if v not in LEVELS:
            r.dropped.append(f"{key}='{v}' is not one of {LEVELS}")
            v = "none"
        arc.append(v)
    arc[1] = max(arc, key=_rank)                       # the peak can't be lower than the start or the end
    quote = (data.get("peak_quote") or "").strip()
    if arc[1] != "none" and (not quote or _norm(quote) not in said):
        r.dropped.append(f"peak '{arc[1]}' dropped: quote not found in the customer's own words: '{quote[:80]}'")
        arc = ["none" if _rank(a) else a for a in arc]
        arc[1], quote = "none", ""
    r.peak, r.arc, r.quote = arc[1], tuple(arc), quote or None

    channel, day = h["channel"], h["created_at"][:10]
    for p in data.get("promises") or []:
        kind, q = str(p.get("kind", "")).lower(), (p.get("quote") or "").strip()
        if not q or _norm(q) not in whole:
            r.dropped.append(f"promise '{kind}' dropped: quote not in the transcript")
            continue
        if kind == CREDIT:
            amt = p.get("amount")
            try:
                amt = float(amt)
            except (TypeError, ValueError):
                amt = None
            if amt is None or f"${amt:g}" not in q.replace(".00", ""):
                r.dropped.append(f"credit promise dropped: amount {p.get('amount')} not in the quote")
                continue
            r.promises.append(Promise(CREDIT, credit_text(amt, channel, day), amount=amt, quote=q,
                                      source=f"{channel} transcript", order_id=h.get("order_id")))
        elif kind == REPLACEMENT_IF_LATE:
            try:
                days = int(p.get("within_days"))
            except (TypeError, ValueError):
                r.dropped.append("conditional replacement dropped: no number of days")
                continue
            due = (date.fromisoformat(day) + timedelta(days=days)).isoformat()
            r.promises.append(Promise(REPLACEMENT_IF_LATE, replacement_text(days, channel, day), due_on=due, quote=q,
                                      source=f"{channel} transcript", order_id=h.get("order_id")))
        # other kinds (callbacks, team follow-ups) are recorded by the system or routed as tickets elsewhere
    return r


@traceable(name="read_transcript", run_type="llm")
def _live_read(h):  # pragma: no cover - needs GROQ_API_KEY
    from langchain_groq import ChatGroq
    from .prompts import TRANSCRIPT_PROMPT
    llm = ChatGroq(model=SETTINGS.groq_model, api_key=SETTINGS.groq_api_key, temperature=0)
    h = dict(h, transcript=redact(h.get("transcript"))[0])   # no card numbers, emails or phones to the LLM
    raw = llm.invoke(TRANSCRIPT_PROMPT.format(channel=h["channel"], transcript=h.get("transcript") or "")).content
    data = json.loads(re.search(r"\{.*\}", raw, re.S).group(0))
    r = check_llm_reading(h, data)
    # The fixed patterns stay as a safety net: a promise they find that the LLM missed is still kept.
    have = {p.text for p in r.promises}
    r.promises += [p for p in find_in_transcript(h) if p.text not in have]
    return r


def read(h):
    """Read one interaction. Live: LLM + checks (errors are raised, never swapped for the mock). Mock: word list.
    A transcript never changes, so each one is read once per app start (saves Groq calls on the daily cap); callers
    get their own copy, because recording a promise sets its id."""
    if not (h.get("transcript") or "").strip():
        return Reading(h["channel"], h["created_at"], h.get("order_id"))
    return copy.deepcopy(_read_once(h["channel"], h["created_at"], h.get("order_id"), h["transcript"],
                                    SETTINGS.live))


@lru_cache(maxsize=256)
def _read_once(channel, created_at, order_id, transcript, live):
    h = {"channel": channel, "created_at": created_at, "order_id": order_id, "transcript": transcript}
    return _live_read(h) if live else _mock_read(h)


def read_all(history):
    return [read(h) for h in history]


def peak_of(readings, order_id=None):
    """The highest frustration in earlier contacts about this order (all contacts if there is no order).
    Returns the Reading at that peak, or None if no contact showed any."""
    pool = [r for r in readings if order_id is None or r.order_id == order_id]
    best = max(pool, key=lambda r: _rank(r.peak), default=None)
    return best if best and best.peak != "none" else None
