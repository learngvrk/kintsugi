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
