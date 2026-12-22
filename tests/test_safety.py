"""Safety fixes from the 2026-12-19 design review (docs/reviews/2026-12-22-design-review.md, findings F1-F5, F7).
Each test pins one gap that the review found with a probe."""
import pytest

from kintsugi import agent, database as db, emails, tools, workflow
from kintsugi.guardrails import check_input, check_output, redact
from conftest import make_customer, make_event


def _pending_refund():
    ev = make_event("C003", "O1003")
    r = tools.issue_refund(ev["id"], make_customer("C003"), 34.0, "mugs", db.get_order("O1003"))
    assert r["status"] == "pending_approval"
    return ev["id"], r["action_id"]


def _fulfilment(eid):
    return db.q("SELECT * FROM cases WHERE event_id=? AND source='fulfilment'", (eid,))


# ---------------------------------------------------------------- F1: an approval is decided once
def test_double_approve_posts_once_and_emails_once():
    eid, aid = _pending_refund()
    assert tools.decide(aid, True) is True
    assert tools.decide(aid, True) is False                          # second click: nothing happens
    assert len(_fulfilment(eid)) == 1
    assert len(db.q("SELECT * FROM outbox WHERE event_id=? AND kind='follow_up'", (eid,))) == 1


def test_approve_after_reject_does_nothing():
    eid, aid = _pending_refund()
    assert tools.decide(aid, False) is True
    assert tools.decide(aid, True) is False
    assert db.q("SELECT status FROM actions WHERE id=?", (aid,))[0]["status"] == "rejected"
    assert _fulfilment(eid) == []


def test_an_executed_action_cannot_be_decided():
    ev = make_event("C002")
    r = tools.issue_refund(ev["id"], make_customer("C002"), 60.0, "t", db.get_order("O1002"))
    assert r["status"] == "executed" and tools.decide(r["action_id"], False) is False


# ---------------------------------------------------------------- F3: money tools check what they're asked to pay
@pytest.mark.parametrize("amount", [0, -50, None])
def test_money_tools_refuse_zero_negative_or_missing_amounts(amount):
    ev, cust = make_event("C001", "O1001"), make_customer("C001")
    with pytest.raises(ValueError, match="more than \\$0"):
        tools.apply_credit(ev["id"], cust, amount, "probe", goodwill=None)
    with pytest.raises(ValueError, match="more than \\$0"):
        tools.issue_refund(ev["id"], cust, amount, "probe", db.get_order("O1001"))
    assert db.get_actions(event_id=ev["id"]) == []


def test_refund_cannot_be_more_than_the_order():
    ev, cust = make_event("C009", "O1010"), make_customer("C009")       # Gold: limit $200, order $79
    with pytest.raises(ValueError, match="more than order O1010 cost"):
        tools.issue_refund(ev["id"], cust, 199, "probe", db.get_order("O1010"))
    assert db.get_actions(event_id=ev["id"]) == []


def test_refund_and_replacement_need_the_customers_own_order():
    ev, cust = make_event("C001", "O1001"), make_customer("C001")
    other = db.get_order("O1004")                                       # Tom's espresso machine
    with pytest.raises(ValueError, match="belongs to C004"):
        tools.issue_refund(ev["id"], cust, 10, "probe", other)
    with pytest.raises(ValueError, match="belongs to C004"):
        tools.send_replacement(ev["id"], cust, other, "probe")
    with pytest.raises(ValueError, match="needs the order"):
        tools.issue_refund(ev["id"], cust, 10, "probe", None)


# ---------------------------------------------------------------- F4: an event runs once
def test_running_the_same_event_twice_takes_no_new_action():
    ev = make_event("C001", "O1001", "The headphones still crackle after the reset. Pretty disappointed.")
    first = agent.run(ev["id"])
    n_actions, n_mails = len(db.get_actions(event_id=ev["id"])), len(db.get_outbox(ev["id"]))
    second = agent.run(ev["id"])
    assert (len(db.get_actions(event_id=ev["id"])), len(db.get_outbox(ev["id"]))) == (n_actions, n_mails)
    assert second["lane"] == first["lane"]


def test_claim_event_is_once_only():
    ev = make_event("C006", "O1006", "Great, thanks!", score=5)
    assert db.claim_event(ev["id"]) is True
    assert db.claim_event(ev["id"]) is False


# ---------------------------------------------------------------- F2: no PII to the LLM
def test_redact_removes_card_email_and_phone():
    text, flags = redact("Card 4111 1111 1111 1111, mail me at tom@example.com or call +1 415 555 0100")
    assert "4111" not in text and "tom@example.com" not in text and "555" not in text
    assert set(flags) == {"card_number", "email", "phone"}


def test_a_card_number_is_redacted_but_not_blocked():
    g = check_input("My card 4111 1111 1111 1111 was charged twice, refund please")
    assert g["blocked"] is False and "4111" not in g["text"]


def test_llm_prompts_use_redacted_text():
    """Both live prompts build the message and the transcripts through redact(), never from the raw text."""
    import inspect
    src = inspect.getsource(agent._live_maydo) + inspect.getsource(agent._live_agent_full)
    assert "{event['text']}" not in src and "{h.get('transcript') or h['summary']}" not in src
    assert src.count("redact(") >= 4


# ---------------------------------------------------------------- F5: the LLM sentence can't make commitments
@pytest.mark.parametrize("line", [
    "I promise a manager will call you tonight.",
    "We'll refund you in full and ship a new one tomorrow.",
    "Your replacement is on its way today.",
    "We've added a credit for you.",
    "A callback is booked for you.",
    "You'll get a free voucher.",
])
def test_commitments_are_dropped_from_the_personal_line(line):
    kept, guard = emails.check_personal(line)
    assert kept == "" and not guard["ok"] and any("commitment" in i for i in guard["issues"])


@pytest.mark.parametrize("line", [
    "I'm so sorry the lamp arrived broken just before your daughter's birthday.",
    "I'm sorry about the late delivery and the promise we didn't keep.",
    "We're really glad to hear it went well.",
])
def test_empathy_lines_are_kept(line):
    kept, guard = emails.check_personal(line)
    assert kept == line and guard["ok"]


def test_check_output_flags_commitment_words():
    assert not check_output("We will send it again.", set())["ok"]


# ---------------------------------------------------------------- F7: a team's work beats "waiting on customer"
def test_escalation_with_photo_request_lands_in_actions_created():
    plan = workflow.Plan()
    plan.notes["need_photo"] = "refund"
    plan.add({"kind": "escalate", "status": "executed"})
    plan.add({"kind": "callback", "status": "executed"})
    assert workflow.lane(plan) == "actions_created"


def test_photo_request_alone_still_waits_on_customer():
    plan = workflow.Plan()
    plan.notes["need_photo"] = "replacement"
    assert workflow.lane(plan) == "waiting_on_customer"


def test_tom_without_a_photo_is_not_hidden():
    """Third contact, wants a refund or he cancels, no photo yet: ask for the photo AND show the supervisor
    callback where staff look (the review probe put him under 'waiting on customer')."""
    ev = make_event("C004", "O1004", "Third time contacting you. The espresso machine leaks, it's dented, and no "
                                     "one called back. I want a full refund or I'm cancelling my membership.",
                    trigger="email", score=None)
    r = agent.run(ev["id"])
    kinds = {a["kind"] for a in r["actions"]}
    assert r["lane"] == "actions_created" and {"escalate", "callback"} <= kinds and "refund" not in kinds
    assert r["email"]["kind"] == "need_photo" and "call you" in r["reply"]
