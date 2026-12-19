"""Stage 7: the customer email. Every fact comes from the ledger; only one LLM sentence, checked."""
import pytest

from kintsugi import emails
from kintsugi.workflow import Plan

CUST = {"name": "Marcus Lee"}
ORDER = {"id": "O1002", "item": "Running shoes"}


def plan(actions=(), human=(), **notes):
    p = Plan()
    p.actions, p.human_reasons, p.notes = list(actions), list(human), notes
    return p


PROMISED = {"kind": "credit", "amount": 10.0, "status": "executed", "credit_type": "promised",
            "promise": {"source": "call transcript"}}
GOODWILL = {"kind": "credit", "amount": 5.0, "status": "executed", "credit_type": "goodwill"}


@pytest.mark.parametrize("p, held, sentiment, expected", [
    (plan(), True, "negative", "held_nothing_done"),
    (plan([{"kind": "refund", "amount": 649, "status": "pending_approval"}]), False, "negative", "waiting_approval"),
    (plan(human=["goodwill cap reached"]), False, "negative", "held_next_step"),
    (plan(need_photo="replacement"), False, "negative", "need_photo"),
    (plan(callback={"who": "senior agent", "when": "Sun 20 Dec, 10:00"}), False, "negative", "actions_taken"),
    (plan(tracking_update=True), False, "negative", "actions_taken"),
    (plan(), False, "positive", "thanks"),
    (plan([GOODWILL]), False, "negative", "resolved"),
])
def test_template_choice(p, held, sentiment, expected):
    assert emails.choose(p, held, sentiment) == expected


def test_credits_line_gives_total_then_breakdown():
    line = emails.credits_line([PROMISED, GOODWILL])
    assert line.startswith("We've added $15 to your account: the $10 you were promised on your call")
    assert "plus $5 for the late delivery" in line


def test_credits_line_promised_only_and_goodwill_only():
    assert emails.credits_line([PROMISED]).startswith("We've applied the $10 credit you were promised on your call")
    assert emails.credits_line([GOODWILL]) == "We've added a $5 credit to your account for the late delivery."
    assert emails.credits_line([{**GOODWILL, "status": "pending_approval"}]) == ""


def test_replacement_line_mentions_return_label_only_when_needed():
    rep = {"kind": "replace", "amount": 249, "status": "executed"}
    assert "prepaid return label" in emails.actions_line([{**rep, "return_label": True}], ORDER)
    assert "no need to return anything" in emails.actions_line([rep], ORDER)


def test_personal_line_is_cut_to_one_sentence():
    line, guard = emails.check_personal("  I'm sorry about the late shoes.   We value you!  ")
    assert line == "I'm sorry about the late shoes." and guard["ok"]


def test_personal_line_with_an_amount_is_dropped():
    line, guard = emails.check_personal("We've added $25 for you.")
    assert line == "" and not guard["ok"]


def test_mock_personal_line():
    assert emails.mock_personal_line({"sentiment": "positive"}, ORDER).startswith("We're really glad")
    assert emails.mock_personal_line({"sentiment": "negative", "root_causes": ["late_delivery"]}, ORDER) == \
        "I'm sorry about the late delivery."


def test_build_fills_template_and_drops_empty_lines():
    event = {"order_id": "O1002"}
    p = plan([PROMISED, GOODWILL], callback={"who": "senior agent", "when": "Sun 20 Dec, 10:00"})
    kind, subject, body = emails.build(event, CUST, ORDER, p, False, {"sentiment": "negative"}, "Sorry, Marcus.")
    assert kind == "actions_taken" and subject == "An update on your request about order O1002"
    assert body.startswith("Hi Marcus,") and "$15" in body and "call you before Sun 20 Dec, 10:00" in body
    assert "{" not in body and "\n\n\n" not in body


def test_need_photo_email_asks_for_a_photo():
    _, _, body = emails.build({"order_id": "O1003"}, {"name": "Elena Garcia"}, {"item": "Ceramic mug set"},
                              plan(need_photo="replacement"), False, {"sentiment": "negative"})
    assert "photo of the damaged ceramic mug set" in body


def test_follow_up_email():
    subject, body = emails.follow_up(CUST, "Your refund of $50 has been approved.")
    assert "Marcus" in body and "$50" in body and subject
