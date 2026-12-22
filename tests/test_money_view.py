"""One view of a customer's money (refunds table + customer_transactions view): money in and money out in one
place, so every check and the agent's billing tool see the same picture, and the actions ledger and the money
records can't disagree."""
import json
import sqlite3

from kintsugi import agent, agent_behind as ab, database as db, tools
from conftest import make_customer, make_event

CHARGED_TWICE = "I was charged twice for something a while ago. Please refund the extra charge."


def _out(action_id):
    return db.q("SELECT * FROM refunds WHERE action_id=?", (action_id,))[0]


def test_every_money_action_writes_its_money_out_row_with_the_same_amount():
    ev, cust = make_event("C002", "O1002"), make_customer("C002")
    credit = tools.apply_credit(ev["id"], cust, 10.0, "promised", goodwill=None)
    refund = tools.issue_refund(ev["id"], cust, 20.0, "test", db.get_order("O1002"))
    for r, kind in ((credit, "credit"), (refund, "refund")):
        row = _out(r["action_id"])
        assert row["kind"] == kind and row["amount"] == r["amount"] and row["order_id"] == "O1002"
        assert row["status"] == "approved" and row["source"] == "kintsugi"
    assert _out(credit["action_id"])["credit_type"] == "promised"


def test_staff_decisions_move_the_money_out_row():
    ev, cust = make_event("C002", "O1002"), make_customer("C002")
    order = db.get_order("O1002")
    b = tools.send_replacement(ev["id"], cust, order, "test", needs_approval=True)
    assert _out(b["action_id"])["status"] == "pending_approval"
    tools.decide(b["action_id"], False)
    assert _out(b["action_id"])["status"] == "rejected"
    assert tools.paid_for_order("O1002") == 0                    # a rejected replacement never happened
    a = tools.issue_refund(ev["id"], cust, 50.0, "test", order, needs_approval=True)
    tools.decide(a["action_id"], True)
    assert _out(a["action_id"])["status"] == "paid"            # approved, then fulfilment sent it out
    assert tools.paid_for_order("O1002") == 50.0


def test_a_pending_refund_already_counts_so_nothing_is_paid_twice():
    ev, cust = make_event("C002", "O1002"), make_customer("C002")
    tools.issue_refund(ev["id"], cust, 119.0, "test", db.get_order("O1002"), needs_approval=True)
    assert tools.paid_for_order("O1002") == 119.0


def test_lenas_chat_refund_is_money_out_in_the_view():
    rows = db.transactions("O1010")
    assert [r["kind"] for r in rows].count("charge") == 2
    ref = [r for r in rows if r["kind"] == "refund"][0]
    assert ref["reverses"] == "PAY-O1010-2" and ref["status"] == "paid" and ref["source"] == "chat agent"


def test_after_a_duplicate_refund_the_agent_sees_it_and_proposes_nothing_owed():
    """Live run 22 Dec, case 6: Priya's duplicate was already refunded by an earlier case, but the agent's billing
    tool showed only charges, so it proposed refunding it again. Now the refund is in the view it reads."""
    first = db.add_event("C001", None, "email", CHARGED_TWICE, None, None, False)
    with ab.forced(True):
        agent.run(first)
    view = ab.ReadTools(make_customer("C001"), db.account_of("C001")).payments("O1007")
    refund = [t for t in view["transactions"] if t["kind"] == "refund"][0]
    assert refund["reverses"] == "PAY-O1007-2" and refund["source"] == "kintsugi"
    assert view["open_duplicate_charges"] == []
    # A second agent plan for the same charge is dropped for the reason in the records, not the quote.
    ok, dropped = ab.check_plan({"actions": [{"kind": "refund", "order_id": "O1007", "reason_code": "duplicate_charge",
                                              "evidence": "a quote that is nowhere"}]},
                                make_customer("C001"), [CHARGED_TWICE])
    assert not ok and "no open second charge" in dropped[0][1]


def test_dropped_actions_keep_their_evidence_in_the_trace(monkeypatch):
    plan = {"summary": "refund it", "actions": [{"kind": "refund", "order_id": "O1006", "reason_code": "duplicate_charge",
                                                  "evidence": "my bank shows two payments"}]}
    monkeypatch.setattr(ab, "_mock_loop", lambda run, rt, text: ab.Outcome("plan", plan))
    eid = db.add_event("C006", None, "email", "I was charged twice last month, refund the extra charge.", None,
                       None, False)
    with ab.forced(True):
        agent.run(eid)
    row = db.q("SELECT data_json FROM decision_trace WHERE event_id=? AND step='Agent plan (checked by code)'",
               (eid,))[0]
    dropped = json.loads(row["data_json"])["dropped"]
    assert dropped == [{"kind": "refund", "reason_code": "duplicate_charge", "order_id": "O1006",
                        "evidence": "my bank shows two payments",
                        "why": "billing records show no open second charge on O1006"}]


def test_an_older_demo_database_gets_money_out_rows_for_its_ledger(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db()
    ev, cust = make_event("C002", "O1002"), make_customer("C002")
    a = tools.apply_credit(ev["id"], cust, 10.0, "promised", goodwill=None)
    no_order = make_event("C001", None)       # the agent found the order: the case itself names none
    d = tools.refund_duplicate_charge(no_order["id"], make_customer("C001"), db.open_duplicate_charges("O1007")[0])
    conn = sqlite3.connect(path)
    conn.execute("DELETE FROM refunds")          # as before this change: the ledger row only
    conn.execute("PRAGMA user_version=6")
    conn.commit()
    conn.close()
    db.init_db()
    assert _out(a["action_id"])["amount"] == 10.0
    assert _out(d["action_id"])["order_id"] == "O1007" and db.open_duplicate_charges("O1007") == []
    assert len(db.q("SELECT * FROM refunds WHERE source='chat agent'")) == 1
