"""Signal extraction (stage 3). mock: rule-based lexicon. live: one LLM call returning JSON, checked by code.

Besides sentiment, causes and wants, the signals carry the customer's own words for a date (deadline_phrase,
"before my trip next Friday"). Code turns the phrase into a date (kintsugi/dates.py); the decision table uses it
for the express re-ship rule (D7-reship). The LLM copies words, code computes the date, the rule decides.
"""
import json
import re
from datetime import timedelta

from . import clock, dates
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
TOPICS = ("human_agent", "product", "website", "delivery", "ordering", "account", "billing", "other")
_TOPIC_WORDS = [("human_agent", ("agent", "on the phone", "the chat", "called", "promised", "rude", "no one called")),
                ("product", ("broken", "faulty", "crackl", "leak", "dent", "quality", "size", "colour", "color")),
                ("website", ("website", "site", "checkout", "app", "photo on")),
                ("delivery", ("deliver", "late", "arriv", "tracking", "courier", "carrier", "came")),
                ("ordering", ("ordered", "order by mistake", "wrong item", "cancel the order")),
                ("account", ("account", "membership", "password", "login")),
                ("billing", ("charge", "refund", "payment", "card", "bank", "invoice", "credit"))]
# Risks: closed list, the topics come from rules/policy.yaml (risks:). The mock finds them by keyword; live, the LLM
# answers the question and quotes the customer. Code checks every quote (agent.ground_risks).
_RISK_WORDS = [("payment_dispute", ("disput", "chargeback", "charge back", "charged back")),
               ("fraud_signs", ("not my order", "didn't place", "did not place", "never ordered", "unauthorised",
                                "unauthorized", "someone used my card")),
               ("legal_threat", ("lawyer", "solicitor", "legal action", "trading standards", "take you to court",
                                 "sue you")),
               ("safety", ("injur", "burned", "burnt", "electric shock", "caught fire", "unsafe", "cut my"))]
LEVELS = ("low", "medium", "high")
SENTIMENTS = ("positive", "neutral", "negative")
DEADLINE_HORIZON_DAYS = 90     # a date further out than this (or in the past) is not a usable deadline


def mock_deadline(text, today):
    """Offline: find the date words in the text (the LLM's job live), then resolve them the same way as live."""
    return dates.resolve(dates.find_phrase(text), today)


def _sentence_with(text, word):
    for s in re.split(r"(?<=[.!?])\s+", text):
        if word in s.lower():
            return s.strip()
    return text.strip()


def mock_risks(text):
    low = text.lower()
    found = []
    for topic, words in _RISK_WORDS:
        w = next((w for w in words if w in low), None)
        if w:
            found.append({"topic": topic, "quote": _sentence_with(text, w)})
    return found or [{"topic": "none", "quote": ""}]


def mock_topics(text):
    low = text.lower()
    return [t for t, words in _TOPIC_WORDS if any(w in low for w in words)] or ["other"]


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
            "urgency": urgency, "churn_risk": churn, "deadline_phrase": dates.find_phrase(text),
            "deadline": d.isoformat() if d else None, "topics": mock_topics(text), "risks": mock_risks(text)}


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
    out["topics"] = [t if t in TOPICS else "other" for t in _as_str_list(out.get("topics"), "other")]
    out["risks"] = check_risks(out.get("risks"))
    # The LLM copies the customer's words; code resolves them. Any date the LLM computed itself is ignored.
    out["deadline_phrase"] = str(out.get("deadline_phrase") or "").strip()[:80]
    d = dates.resolve(out["deadline_phrase"], today)
    out["deadline"] = d.isoformat() if d and today <= d <= today + timedelta(days=DEADLINE_HORIZON_DAYS) else None
    return out


def check_risks(raw):
    """The risk answer from the LLM: a list of {topic, quote}. "none" must be chosen explicitly; a missing answer is
    kept as unanswered (it shows in the trace and the evals) rather than read as "nothing to worry about". A topic
    outside the list becomes other_concern (the quote still goes to staff)."""
    from .policy import POLICY
    if raw is None:
        return [{"topic": "unanswered", "quote": ""}]
    items = raw if isinstance(raw, list) else [raw]
    out = []
    for r in items:
        if isinstance(r, str):
            r = {"topic": r}
        if not isinstance(r, dict):
            continue
        topic = str(r.get("topic") or "").strip().lower()
        if topic == "none":
            continue
        out.append({"topic": topic if POLICY.risk(topic) else "other_concern",
                    "quote": str(r.get("quote") or "").strip()[:300]})
    return out or [{"topic": "none", "quote": ""}]


def _live(text, today):  # pragma: no cover - needs GROQ_API_KEY
    from .llm import chat
    raw = chat().invoke(SIGNALS_PROMPT.format(text=text)).content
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
