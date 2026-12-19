"""Central config.

Live is the default. Mock runs ONLY when the app is launched with the word mock:
    streamlit run app.py mock           (web app; `-- mock` and `--mock` work too)
    python evals.py mock                (evals)
    KINTSUGI_MODE=mock pytest           (unit tests; tests/conftest.py sets it)
In live mode nothing falls back to mock: a failure is shown as a failure.
"""
import os
import sys
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
# Read BEFORE .env is loaded: only the shell (or tests/conftest.py) can switch to mock this way, never an old line
# left in .env, so the app still starts live unless someone asks for mock on purpose.
_SHELL_MODE = os.environ.get("KINTSUGI_MODE", "").strip().lower()
load_dotenv(ROOT / ".env")

# Fixed at launch; no runtime switch. KINTSUGI_MODE=mock in the shell does the same as the word mock (pytest sets
# it, so tests never call Groq). Never set as a fallback: live failures stay failures.
MOCK = any(a.lower().lstrip("-") == "mock" for a in sys.argv[1:]) or _SHELL_MODE == "mock"
MODE = "mock" if MOCK else "live"
DB_PATH = ROOT / os.getenv("KINTSUGI_DB", "data/kintsugi.db")
KNOWLEDGE_DIR = ROOT / "knowledge"

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
QDRANT_URL = os.getenv("QDRANT_URL", "")
BUSINESS_NAME = os.getenv("BUSINESS_NAME", "Brightway")  # the retailer that runs Kintsugi (demo brand)
QDRANT_API_KEY = os.getenv("QDRANT_API_KEY", "")
QDRANT_COLLECTION = os.getenv("QDRANT_COLLECTION", "kintsugi_policies")

# LangSmith tracing. LangChain reads these env vars itself; we only report on them.
LANGSMITH_TRACING = os.getenv("LANGSMITH_TRACING", "").strip().lower() == "true"
LANGSMITH_API_KEY = os.getenv("LANGSMITH_API_KEY", "")
LANGSMITH_PROJECT = os.getenv("LANGSMITH_PROJECT", "default")


def tracing_on() -> bool:
    return LANGSMITH_TRACING and bool(LANGSMITH_API_KEY)


def traceable(**kw):
    """langsmith.traceable when installed (a no-op unless tracing is on), else a pass-through."""
    try:
        from langsmith import traceable as _t
        return _t(**kw)
    except ImportError:
        return lambda f: f

# Auto-approve limits per tier (USD). Anything above goes to the staff approval queue.
TIER_LIMITS = {
    "Gold":   {"refund": 200, "credit": 100, "replace": 250},
    "Silver": {"refund": 75,  "credit": 40,  "replace": 100},
    "Bronze": {"refund": 25,  "credit": 15,  "replace": 40},
}

# Goodwill cap: at most this many goodwill credits per window. Enforced inside the apply_credit tool, so it holds
# in mock AND live mode. Whether it counts per profile or per account comes from policy (knowledge/policies.md).
GOODWILL_CAP = 1
GOODWILL_WINDOW_DAYS = 30
# Late-delivery goodwill amount per tier (knowledge/policies.md). A credit an agent already promised counts toward it:
# pay the promise, then top up to this amount at most. The two never stack in full.
GOODWILL_AMOUNT = {"Gold": 25, "Silver": 15, "Bronze": 10}


def is_live() -> bool:
    return not MOCK


def missing_live_keys() -> list:
    """Keys live mode cannot run without. Shown in the UI; never a reason to switch to mock."""
    return [] if MOCK else [k for k, v in {"GROQ_API_KEY": GROQ_API_KEY}.items() if not v]


def mode_label() -> str:
    if MOCK:
        return "MOCK (launched with mock)"
    local = any(h in (QDRANT_URL or "") for h in ("localhost", "127.0.0.1"))
    parts = ["Groq", ("Qdrant (local)" if local else "Qdrant Cloud") if QDRANT_URL else "in-memory Qdrant"]
    if tracing_on():
        parts.append("LangSmith")
    return "LIVE (" + " + ".join(parts) + ")"

# Policy thresholds (knowledge/policies.md), kept here with the amounts so the decision table and the policy text use
# the same numbers. Days are counted from the promised delivery date in the order record.
LATE_GOODWILL_AFTER_DAYS = 3     # goodwill only when a DELIVERED order arrived more than 3 days after the promised date
CARRIER_TRACE_AFTER_DAYS = 7     # an order still in transit more than 7 days past the promised date gets a carrier trace
PHOTO_REQUIRED_ABOVE = 10.0      # a damage claim on an item above $10 needs a photo before a refund or replacement
RETURN_REQUIRED_ABOVE = 10.0     # a replacement for a non-fragile item above $10 comes with a return label
FRAGILE_WORDS = ("mug", "ceramic", "glass", "vase", "plate", "bowl", "porcelain")  # fragile items are never returned
