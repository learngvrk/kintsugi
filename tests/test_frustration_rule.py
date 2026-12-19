"""D6b: high frustration in an earlier contact AND a broken promise -> escalate + callback. Frustration on its own
only raises the priority of the cases the table opens (Ranjith, 19 Dec 2026)."""
import pytest

from kintsugi import database as db, memory, workflow
from kintsugi.facts import build_facts
from kintsugi.promises import CREDIT, Promise
from kintsugi.transcripts import Reading
from conftest import FIXED_NOW, make_event


def decide(cid, order_id, peak, promises, signals=None, causes=("none",), order_facts=None):
    ev = make_event(cid, order_id)
    order = db.get_order(order_id)
    ctx = {"customer": db.get_customer(cid), "order": order, "repeat_contacts": 1, "open_promises": [],
           "order_facts": order_facts or {"order_id": order_id, "amount": order["amount"], "delivered": True,
                                          "delivered_on": "2026-12-12", "days_late": 0, "fragile": False,
                                          "carrier_status": "delivered"},
           "readings": [Reading("chat", "2026-12-14T10:00", order_id, peak=peak,
                                quote="this is ridiculous" if peak != "none" else None)],
           "promises": promises}
    s = {"root_causes": list(causes), "wants": ["credit"], "sentiment": "negative", "churn_risk": "low",
         "urgency": "low", **(signals or {})}
    ctx["facts"] = build_facts(ev, ctx, s, FIXED_NOW.date())
    return workflow.decide_and_act(ev, ctx, s, [], memory.WorkingMemory(ev), [])


def credit():
    return [Promise(CREDIT, "Apply $20 credit (promised on chat, 2026-12-14)", amount=20.0, source="chat transcript")]


def test_high_frustration_and_broken_promise_books_a_callback():
    plan = decide("C009", "O1010", "high", credit())
    assert "D6b" in plan.rows and [a["kind"] for a in plan.actions] == ["credit", "escalate", "callback"]
    assert plan.notes["callback"]["who"] == "supervisor"                     # Lena is Gold
    assert "this is ridiculous" in plan.notes["callback"]["reasons"][0]


def test_silver_customer_gets_a_senior_agent():
    plan = decide("C002", "O1002", "high", credit())
    assert plan.notes["callback"]["who"] == "senior agent"


@pytest.mark.parametrize("peak", ["none", "mild"])
def test_broken_promise_without_high_frustration_is_just_paid(peak):
    plan = decide("C009", "O1010", peak, credit())
    assert [a["kind"] for a in plan.actions] == ["credit"] and "D6b" not in plan.rows


def test_high_frustration_without_a_broken_promise_books_no_callback_but_raises_priority():
    plan = decide("C009", "O1010", "high", [], causes=("other",))      # D10: no row matched -> review case
    assert [a["kind"] for a in plan.actions] == ["case"] and "callback" not in plan.notes
    assert db.get_cases()[0]["priority"] == "high"


def test_without_frustration_the_same_case_keeps_normal_priority():
    decide("C009", "O1010", "none", [], causes=("other",))
    assert db.get_cases()[0]["priority"] == "normal"
