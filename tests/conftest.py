"""Shared test setup. Every test runs offline, on its own temporary database, at a fixed "now".

- KINTSUGI_MODE=mock is set before kintsugi is imported, so no test can call Groq, Qdrant or LangSmith.
- The database path points at a temp file per test; data/kintsugi.db is never touched.
- clock.now is frozen, so seed dates ("delivered 8 days ago"), promise due dates and the goodwill window are
  the same on every run.
"""
import os
import sys
from datetime import datetime
from pathlib import Path

os.environ["KINTSUGI_MODE"] = "mock"
# Set before kintsugi.settings loads .env (load_dotenv never overrides), so a developer's .env can't send test runs to LangSmith.
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from kintsugi import clock, database as db  # noqa: E402
from kintsugi.settings import SETTINGS  # noqa: E402

assert SETTINGS.mock, "tests must run in mock mode"

FIXED_NOW = datetime(2026, 12, 19, 10, 0, 0)


def use_db(monkeypatch, path):
    """Point the code at a fresh database file and seed it."""
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db()


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(clock, "now", lambda: FIXED_NOW)
    use_db(monkeypatch, tmp_path / "kintsugi.db")


# ---------- small builders for test data ----------
def make_customer(cid="C002", **over):
    """A seeded customer (C002 = Marcus, Silver, account A-PEAK), with any fields overridden."""
    return {**db.get_customer(cid), **over}


def make_order(**over):
    base = {"id": "O9999", "customer_id": "C002", "item": "Running shoes", "amount": 119.0, "status": "delivered",
            "ordered_on": "2026-12-01", "shipping_method": "standard", "promised_on": "2026-12-05",
            "shipped_on": "2026-12-03", "delivered_on": "2026-12-05", "carrier_status": "delivered"}
    return {**base, **over}


def make_event(cid="C002", order_id="O1002", text="test", trigger="survey", score=2, photo=False):
    eid = db.add_event(cid, order_id, trigger, text, score, None, photo)
    return db.get_event(eid)
