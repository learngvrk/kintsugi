"""Check each live connection and index the policies into Qdrant. Never prints secrets.

Run:  .venv/bin/python scripts/check_live.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from kintsugi.settings import SETTINGS  # noqa: E402  (loads .env)
from kintsugi.tracing import tracing_on  # noqa: E402

ok = True


def report(name, passed, detail):
    global ok
    ok &= passed
    print(f"{'PASS' if passed else 'FAIL'}  {name:<10} {detail}")


# 1. Mode
report("Mode", SETTINGS.live, "live (default; the app only runs mock when launched with mock)")

# 2. Groq
key = SETTINGS.groq_api_key
if not key:
    report("Groq", False, "GROQ_API_KEY is empty")
elif key.startswith("xai-"):
    report("Groq", False, "this looks like an xAI Grok key; this app needs a Groq key (starts with gsk_)")
else:
    try:
        from langchain_groq import ChatGroq
        out = ChatGroq(model=SETTINGS.groq_model, api_key=key, temperature=0).invoke("Reply with the word: ready")
        report("Groq", True, f"{SETTINGS.groq_model} answered: {out.content.strip()[:40]!r}")
    except Exception as e:
        report("Groq", False, f"{type(e).__name__}: {str(e)[:150]}")

# 3. Qdrant
if True:
    try:
        from kintsugi import retrieval
        n = retrieval.index_policies(recreate=True)
        hits = retrieval._live_search("late delivery refund", 2)
        where = (("Qdrant (local)" if any(h in SETTINGS.qdrant_url for h in ("localhost", "127.0.0.1")) else "Qdrant Cloud")
                 if SETTINGS.qdrant_url else "in-memory Qdrant (QDRANT_URL empty)")
        report("Qdrant", True, f"{where}: indexed {n} policy chunks into '{SETTINGS.qdrant_collection}'; "
                               f"test search -> {[h['title'] for h in hits]}")
    except Exception as e:
        report("Qdrant", False, f"{type(e).__name__}: {str(e)[:150]}")

# 4. LangSmith
if not tracing_on():
    report("LangSmith", False, "set LANGSMITH_TRACING=true and LANGSMITH_API_KEY")
else:
    try:
        from langsmith import Client
        c = Client()
        list(c.list_projects(limit=1))
        report("LangSmith", True, f"key accepted; traces go to project '{SETTINGS.langsmith_project}'")
    except Exception as e:
        report("LangSmith", False, f"{type(e).__name__}: {str(e)[:150]}")

print("\nAll live connections OK." if ok else "\nFix the FAIL lines above, then run this again.")
sys.exit(0 if ok else 1)
