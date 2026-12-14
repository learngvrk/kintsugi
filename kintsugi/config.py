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
    return "LIVE (Groq + Qdrant)" if is_live() else "MOCK (offline, no keys)"
