"""Signal extraction. mock: rule-based lexicon. live: Groq LLM with structured output."""
import json
import re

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


def _mock(text, score):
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
    return {"sentiment": sentiment, "strength": strength, "root_causes": causes or ["none"],
            "wants": wants or (["nothing"] if sentiment == "positive" else ["acknowledgement"]),
            "urgency": urgency, "churn_risk": churn}


def _live(text):  # pragma: no cover - needs GROQ_API_KEY
    from langchain_groq import ChatGroq
    llm = ChatGroq(model=SETTINGS.groq_model, api_key=SETTINGS.groq_api_key, temperature=0)
    raw = llm.invoke(SIGNALS_PROMPT.format(text=text)).content
    data = json.loads(re.search(r"\{.*\}", raw, re.S).group(0))
    data.setdefault("root_causes", [data.pop("root_cause", "unknown")])

    def as_str_list(v, default):  # the LLM sometimes returns null, a bare string, or [null]
        items = v if isinstance(v, list) else [v]
        items = [str(x) for x in items if x not in (None, "")]
        return items or [default]

    data["root_causes"] = as_str_list(data.get("root_causes"), "none")
    data["wants"] = as_str_list(data.get("wants"), "acknowledgement")
    return data


def extract(text, score=None):
    """Live: the LLM extracts signals and any error is raised. Mock (launched with mock only): keyword rules."""
    if SETTINGS.live:
        return _live(text)
    return _mock(text, score)
