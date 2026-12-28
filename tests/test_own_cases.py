"""Contacts and cases a person writes: checked before use, read by the agent like demo contacts, saved and run again."""
import pytest
import yaml

import evals
from kintsugi import agent, database as db, own_cases

CHAT = {"channel": "chat", "days_ago": 3,
        "transcript": "Customer: My mug set came late.\nAgent: Sorry. I'll add a $10 credit to your account.\n"
                      "Customer: This is ridiculous."}
CASE = {"id": "MY-01", "customer_id": "C003", "order_id": "O1003", "trigger": "survey", "score": 2,
        "text": "I never got the credit.", "interactions": [CHAT]}


def test_own_contact_is_read_like_a_demo_one():
    own_cases.add_interaction("C003", "O1003", CHAT)
    eid = db.add_event("C003", "O1003", "survey", "I never got the credit.", 2)
    assert db.get_event(eid)["survey_type"] == "post_interaction"
    r = agent.run(eid)
    assert any("$10" in p["promise"] for p in r["context"]["transcript_promises"])
    assert r["context"]["readings"][0]["peak"] == "high"
    assert db.get_interactions("C003")[0]["summary"] == "My mug set came late."


@pytest.mark.parametrize("change, problem", [
    ({"channel": "fax"}, "channel must be"),
    ({"days_ago": -1}, "days_ago"),
    ({"days_ago": None}, "days_ago"),
    ({"transcript": " "}, "transcript is empty"),
    ({"transcript": "Customer: Hi\nno speaker here"}, "each line must start"),
    ({"transcript": "Agent: Hello"}, "customer says nothing"),
    ({"channel": "email", "transcript": "From: Customer Service (Leo)\nSubject: Hi\n\nHello"}, "customer says nothing"),
    ({"tone": "angry"}, "unknown field"),
])
def test_bad_contact_is_refused(change, problem):
    with pytest.raises(ValueError, match=problem):
        own_cases.add_interaction("C003", "O1003", {**CHAT, **change})
    assert db.get_interactions("C003") == []


def test_hidden_demo_contacts_are_not_read_and_come_back():
    before = db.get_interactions("C002")
    db.show_demo_interactions("C002", False)
    assert db.get_interactions("C002") == [] and db.demo_interactions("C002") == (1, False)
    eid = db.add_event("C002", "O1002", "survey", "Late.", 2)
    assert db.get_event(eid)["survey_type"] == "post_delivery"
    db.init_db()                                     # every page load calls it: it must not undo the choice
    assert db.get_interactions("C002") == []
    db.show_demo_interactions("C002", True)
    assert db.get_interactions("C002") == before


def test_delete_removes_only_own_contacts():
    first = own_cases.add_interaction("C002", "O1002", CHAT)
    own_cases.add_interaction("C002", None, CHAT)
    db.delete_own_interactions("C002", first)
    assert len(db.get_interactions("C002")) == 2
    db.delete_own_interactions("C002")
    assert [h["source"] for h in db.get_interactions("C002")] == ["demo"]


def test_older_database_gets_the_new_columns():
    db.execute("ALTER TABLE interactions DROP COLUMN source")
    db.execute("ALTER TABLE interactions DROP COLUMN hidden")
    db.init_db()
    assert [h["source"] for h in db.get_interactions("C002")] == ["demo"]


def test_save_open_and_replace(tmp_path):
    path = tmp_path / "my.yaml"
    own_cases.apply({**CASE, "customer_id": "C002", "order_id": "O1002", "demo_contacts": False})
    entry = {**CASE, "customer_id": "C002", "order_id": "O1002", "demo_contacts": False,
             "interactions": own_cases.own_interactions("C002")}
    assert own_cases.save(entry, path) is False and own_cases.save(entry, path) is True
    assert own_cases.load(path) == [entry] and "transcript: |" in path.read_text()
    assert own_cases.next_id(own_cases.load(path)) == "MY-02"
    own_cases.apply(own_cases.load(path)[0])         # opening it twice must not double the contacts
    assert own_cases.own_interactions("C002") == entry["interactions"]


def test_runner_uses_the_contacts_of_each_case(tmp_path):
    path = tmp_path / "my.yaml"
    path.write_text(yaml.safe_dump([CASE, {**CASE, "id": "MY-02", "interactions": []}]))
    with_chat, without = evals.run_messages(evals.load_messages(path, tmp_path / "e.db"), tmp_path / "e.db")
    credit = lambda r: [a["amount"] for a in r["actions"] if a["kind"] == "credit"]
    assert 10 in credit(with_chat) and 10 not in credit(without)


@pytest.mark.parametrize("change, problem", [
    ({"interactions": [{**CHAT, "order_id": "O1001"}]}, "interaction 1: order O1001 does not belong"),
    ({"interactions": [{**CHAT, "channel": "fax"}]}, "interaction 1: channel must be"),
    ({"demo_contacts": "no"}, "demo_contacts must be true or false"),
])
def test_runner_refuses_a_bad_case_before_any_llm_call(tmp_path, change, problem):
    path = tmp_path / "my.yaml"
    path.write_text(yaml.safe_dump([{**CASE, **change}]))
    with pytest.raises(ValueError, match=problem):
        evals.load_messages(path, tmp_path / "e.db")


# ---------- own customers and orders ----------
ORDER = {"id": "O2001", "item": "Garden chair", "amount": 60.0, "ordered_days_ago": 12, "promised_days_ago": 7,
         "delivered_days_ago": 3}
OWN = {"id": "MY-05", "customer_id": "C101", "order_id": "O2001", "trigger": "survey", "score": 2,
       "text": "The delivery was late.", "new_customer": {"name": "Nina  Olsen", "tier": "Silver", "lifetime_spend": 300},
       "new_orders": [ORDER]}


@pytest.mark.parametrize("change, status", [
    ({}, "delivered_late"),
    ({"delivered_days_ago": 7}, "delivered"),
    ({"damaged": True}, "delivered_damaged"),
    ({"delivered_days_ago": None}, "in_transit_delayed"),
    ({"delivered_days_ago": None, "promised_days_ago": -2}, "in_transit"),
])
def test_order_status_comes_from_the_dates(change, status):
    own_cases.apply({**OWN, "new_orders": [{**ORDER, **change}]})
    assert db.get_order("O2001")["status"] == status


def test_own_customer_gets_the_same_rules_as_a_demo_one():
    own_cases.apply(OWN)
    db.init_db()                                     # every page load
    cust = db.get_customer("C101")
    assert (cust["name"], cust["email"], cust["account_id"]) == ("Nina Olsen", "nina.olsen@example.com", "A-C101")
    r = agent.run(db.add_event("C101", "O2001", "survey", "The delivery was late.", 2))
    assert r.get("error") is None and [a["amount"] for a in r["actions"] if a["kind"] == "credit"] == [15]


def test_charged_twice_is_a_billing_fact():
    own_cases.apply({**OWN, "new_orders": [{**ORDER, "charged_twice": True}]})
    assert [c["id"] for c in db.open_duplicate_charges("O2001")] == ["PAY-O2001-2"]


@pytest.mark.parametrize("change, problem", [
    ({"id": "O1001"}, "no demo order"), ({"item": " "}, "needs an item"), ({"amount": 0}, "more than 0"),
    ({"amount": float("nan")}, "more than 0"),
    ({"promised_days_ago": 13}, "before the order date"), ({"delivered_days_ago": 13}, "delivery date"),
    ({"ordered_days_ago": -1, "promised_days_ago": -3, "delivered_days_ago": None}, "in the future"),
    ({"delivered_days_ago": None, "damaged": True}, "not delivered"), ({"ordered_days_ago": "12"}, "whole numbers"),
    ({"colour": "red"}, "unknown field"),
])
def test_impossible_order_is_refused(change, problem):
    with pytest.raises(ValueError, match=problem):
        own_cases.put_order("C002", {**ORDER, **change})
    assert db.own_orders("C002") == [] and db.get_order("O1001")["customer_id"] == "C001"


def test_demo_records_are_never_changed():
    with pytest.raises(ValueError, match="demo customer"):
        own_cases.put_customer("C002", {"name": "X", "tier": "Gold"})
    before = db.q("SELECT * FROM orders") + db.q("SELECT * FROM payments")
    own_cases.put_order("C002", ORDER)
    db.delete_own_orders("C002")
    assert db.q("SELECT * FROM orders") + db.q("SELECT * FROM payments") == before


def test_own_records_survive_save_and_run_in_the_evals(tmp_path):
    own_cases.apply(OWN)
    entry = {**OWN, "new_customer": own_cases.own_customer("C101"), "new_orders": own_cases.own_orders("C101")}
    path = tmp_path / "my.yaml"
    own_cases.save(entry, path)
    items = evals.load_messages(path, tmp_path / "e.db")
    assert evals.run_messages(items, tmp_path / "e.db")[0]["error"] is None
    own_cases.apply(items[0])
    assert own_cases.own_orders("C101") == entry["new_orders"]


def test_new_ids_avoid_the_saved_cases(tmp_path, monkeypatch):
    monkeypatch.setattr(own_cases, "PATH", tmp_path / "my.yaml")
    assert (own_cases.next_customer_id(), own_cases.next_order_id()) == ("C101", "O2001")
    own_cases.save(OWN)
    assert (own_cases.next_customer_id(), own_cases.next_order_id()) == ("C102", "O2002")


@pytest.mark.parametrize("change, problem", [
    ({"customer_id": "C002"}, "no demo customer uses"),
    ({"new_customer": {"name": "Nina", "tier": "Platinum"}}, "tier must be"),
    ({"new_customer": None}, "unknown customer_id"),
    ({"order_id": "O2009"}, "does not belong"),
])
def test_runner_refuses_bad_own_records(tmp_path, change, problem):
    path = tmp_path / "my.yaml"
    path.write_text(yaml.safe_dump([{**OWN, **change}]))
    with pytest.raises(ValueError, match=problem):
        evals.load_messages(path, tmp_path / "e.db")
