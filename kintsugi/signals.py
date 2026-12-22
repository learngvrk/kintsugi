"""Signal extraction (stage 3). mock: rule-based lexicon. live: one LLM call returning JSON, checked by code.

Besides sentiment, causes and wants, the signals carry the customer's own date ("before my trip next week") as
an ISO date: the decision table uses it for the express re-ship rule (D7-reship). The LLM only reads the date;
the rule decides.
"""
import json
import re
from datetime import date, timedelta

from . import clock
from .settings import SETTINGS
from .prompts import SIGNALS_PROMPT

NEG = {"disappointed": 2, "broken": 2, "shattered": 2, "late": 1, "never": 2, "still": 1, "leaks": 2,
       "dented": 2, "cancel": 3, "cancelling": 3, "elsewhere": 3, "third time": 3, "no one": 2,
       "nobody": 2, "crackle": 1, "not here": 2, "worst": 3, "angry": 3}
POS = {"great": 2, "thanks": 1, "thank": 1, "quick": 1, "love": 2, "fine": 1, "ok": 0.5, "super": 1}

CAUSES = [
    ("broken_promise", ["promised", "never got", "no one called", "nobody called", "didn't call"]),
    ("damaged_item", ["broken", "shattered", "dented", "damaged", "leaks", "cracked"]),
    ("defective_item", ["crackle", "not working", "stopped working", "faulty", "defect"]),
    ("delayed_shipment", ["not here", "still not", "where is", "when it's arriving", "tracking"]),
    ("late_delivery", ["came late", "arrived late", "late", "slow"]),
]
WANTS = [
    ("refund", ["refund", "money back"]),
    ("replacement", ["replacement", "replace", "new one"]),
    ("credit", ["credit"]),
    ("status_update", ["when", "where is", "tracking", "tell me"]),
]
LEVELS = ("low", "medium", "high")
SENTIMENTS = ("positive", "neutral", "negative")
DEADLINE_HORIZON_DAYS = 90     # a date further out than this (or in the past) is not a usable deadline
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def mock_deadline(text, today):
    """Offline stand-in for the LLM reading the customer's date. Only a few plain phrases."""
    low = text.lower()
    if "tomorrow" in low:
        return today + timedelta(days=1)
    if "next week" in low:
        return today + timedelta(days=7)
    m = re.search(r"\b(?:by|before|on|for)\s+(?:this\s+|next\s+)?(" + "|".join(_WEEKDAYS) + r")\b", low)
    if m:
        ahead = (_WEEKDAYS.index(m.group(1)) - today.weekday()) % 7 or 7
        return today + timedelta(days=ahead)
    return None


def _mock(text, score=None, today=None):
    today = today or clock.today()
    low = text.lower()
    neg = sum(w for k, w in NEG.items() if k in low)
    pos = sum(w for k, w in POS.items() if k in low)
    if score is not None:
        neg += max(0, 3 - score) * 1.5
        pos += max(0, score - 3) * 1.5
    net = pos - neg
    sentiment = "positive" if net > 0.5 else "negative" if net < -0.5 else "neutral"
    strength = min(5, max(1, round(abs(net) / 1.5) + 1))
    causes = [c for c, kws in CAUSES if any(k in low for k in kws)]
    wants = [w for w, kws in WANTS if any(k in low for k in kws)]
    churn = "high" if any(k in low for k in ["cancel", "elsewhere", "membership", "third time"]) else \
        "medium" if sentiment == "negative" and strength >= 3 else "low"
    urgency = "high" if churn == "high" or any(k in low for k in ["next week", "asap", "urgent", "trip"]) else \
        "medium" if sentiment == "negative" else "low"
    d = mock_deadline(text, today)
    return {"sentiment": sentiment, "strength": strength, "root_causes": causes or ["none"],
            "wants": wants or (["nothing"] if sentiment == "positive" else ["acknowledgement"]),
            "urgency": urgency, "churn_risk": churn, "deadline": d.isoformat() if d else None}


def _as_str_list(v, default):
    """The LLM sometimes returns null, a bare string, or [null]."""
    items = v if isinstance(v, list) else [v]
    items = [str(x) for x in items if x not in (None, "")]
    return items or [default]


def check(data, today):
    """Code checks on the LLM's JSON. Labels must come from the fixed lists (a wrong label raises, so the case goes
    to a human instead of being decided on a guess); causes and wants are mapped later (workflow.normalize_*);
    a deadline that isn't a real date within the horizon is dropped."""
    out = dict(data)
    for key, allowed in (("sentiment", SENTIMENTS), ("urgency", LEVELS), ("churn_risk", LEVELS)):
        v = str(out.get(key, "")).strip().lower()
        if v not in allowed:
            raise ValueError(f"signals: {key}={out.get(key)!r} is not one of {allowed}")
        out[key] = v
    try:
        out["strength"] = min(5, max(1, int(out.get("strength", 3))))
    except (TypeError, ValueError):
        out["strength"] = 3
    if "root_causes" not in out and "root_cause" in out:
        out["root_causes"] = out.pop("root_cause")
    out["root_causes"] = _as_str_list(out.get("root_causes"), "none")
    out["wants"] = _as_str_list(out.get("wants"), "acknowledgement")
    d = out.get("deadline")
    try:
        d = date.fromisoformat(str(d)[:10]) if d else None
    except ValueError:
        d = None
    out["deadline"] = d.isoformat() if d and today <= d <= today + timedelta(days=DEADLINE_HORIZON_DAYS) else None
    return out


def _live(text, today):  # pragma: no cover - needs GROQ_API_KEY
    from .llm import chat
    raw = chat().invoke(SIGNALS_PROMPT.format(text=text, today=f"{today:%A} {today.isoformat()}")).content
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        raise ValueError("signals: the LLM answer has no JSON object")
    return check(json.loads(m.group(0)), today)


def extract(text, score=None, today=None):
    """Live: the LLM extracts signals and any error is raised. Mock (launched with mock only): keyword rules."""
    today = today or clock.today()
    if SETTINGS.live:
        return _live(text, today)
    return _mock(text, score, today)
