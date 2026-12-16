"""Central config. Flip KINTSUGI_MODE=live in .env to use the real stack."""
import os
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

MODE = os.getenv("KINTSUGI_MODE", "mock").strip().lower()  # "mock" | "live"
DB_PATH = ROOT / os.getenv("KINTSUGI_DB", "data/kintsugi.db")
KNOWLEDGE_DIR = ROOT / "knowledge"

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
QDRANT_URL = os.getenv("QDRANT_URL", "")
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


def is_live() -> bool:
    return MODE == "live" and bool(GROQ_API_KEY)


def mode_label() -> str:
    if MODE == "live" and not GROQ_API_KEY:
        return "MOCK (live requested but GROQ_API_KEY missing)"
    if not is_live():
        return "MOCK (offline, no keys)"
    parts = ["Groq", "Qdrant Cloud" if QDRANT_URL else "local BM25"]
    if tracing_on():
        parts.append("LangSmith")
    return "LIVE (" + " + ".join(parts) + ")"
