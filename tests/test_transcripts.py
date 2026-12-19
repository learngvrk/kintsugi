"""Transcript reading: frustration from the customer's turns only (peak, not average), and code checks on the
LLM's answer. The LLM itself is never called: live answers are given as saved JSON."""
import pytest

from kintsugi import transcripts as t
from kintsugi.promises import CREDIT, REPLACEMENT_IF_LATE

ANGRY_MIDDLE = """Customer: Hi there, hope you're having a good day.
Agent: Hi Lena, thanks, you too! How can I help?
Customer: My card statement shows two charges of $79 for it.
Customer: Honestly, this is ridiculous. I only noticed because I checked my statement.
Agent: I'm really sorry. And for the trouble, I'll add a $20 credit to your account.
Customer: Fine. Thanks for sorting it.
Customer: You too, bye!"""

EMAIL = """From: Aisha Khan
Subject: Where is my order?

Hi,
Nobody told me anything. This is unacceptable.
Aisha

---

From: Customer Service (Leo)
Subject: RE: Where is my order?

Hi Aisha, sorry. This is ridiculous on our side, I agree.
Leo"""


def _h(text, channel="chat"):
    return {"transcript": text, "channel": channel, "order_id": "O1", "created_at": "2026-12-14T10:00"}


# ---------- whose words count ----------
def test_customer_turns_of_a_chat_skip_the_agent():
    assert t.customer_turns(_h(ANGRY_MIDDLE))[0] == "Hi there, hope you're having a good day."
    assert not any("I'm really sorry" in x for x in t.customer_turns(_h(ANGRY_MIDDLE)))


def test_customer_turns_of_an_email_skip_customer_service_and_headers():
    turns = t.customer_turns(_h(EMAIL, "email"))
    assert turns == ["Hi, Nobody told me anything. This is unacceptable. Aisha"]


# ---------- the point of the design: the peak is not averaged away ----------
def test_polite_opening_and_closing_do_not_hide_the_angry_middle():
    r = t.read(_h(ANGRY_MIDDLE))
    assert r.peak == "high" and r.arc == ("none", "high", "none")
    assert r.quote == "Honestly, this is ridiculous. I only noticed because I checked my statement."


def test_agent_words_never_raise_frustration():
    r = t.read(_h(EMAIL, "email"))
    assert r.quote.startswith("Hi, Nobody told me anything")      # the agent's "ridiculous" is not counted


@pytest.mark.parametrize("turn, level", [
    ("Bit annoying.", "mild"),
    ("It said it would arrive three days ago, it's late.", "mild"),
    ("Two days is fine as long as it's not later than that.", "none"),   # "later" is not "late"
    ("That's what the last person said.", "high"),
    ("Thanks, bye!", "none"),
])
def test_level_of_one_turn(turn, level):
    assert t.level_of(turn) == level


def test_empty_transcript_reads_as_calm():
    r = t.read(_h(""))
    assert r.peak == "none" and r.quote is None and r.promises == []


def test_reading_also_finds_the_promises():
    assert [p.kind for p in t.read(_h(ANGRY_MIDDLE)).promises] == [CREDIT]


def test_peak_of_picks_the_highest_on_this_order():
    calm = t.Reading("chat", "2026-12-10", "O1")
    mild = t.Reading("call", "2026-12-11", "O1", peak="mild", quote="late")
    high_other = t.Reading("email", "2026-12-12", "O2", peak="high", quote="ridiculous")
    assert t.peak_of([calm, mild, high_other], "O1") is mild
    assert t.peak_of([calm, mild, high_other]) is high_other
    assert t.peak_of([calm], "O1") is None


# ---------- live: code checks on the LLM's JSON ----------
def test_llm_reading_that_passes_every_check():
    r = t.check_llm_reading(_h(ANGRY_MIDDLE), {
        "start": "none", "peak": "high", "end": "none",
        "peak_quote": "Honestly, this is ridiculous.",
        "promises": [{"kind": "credit", "amount": 20, "quote": "I'll add a $20 credit to your account."}]})
    assert r.peak == "high" and r.dropped == []
    assert [(p.kind, p.amount, p.text) for p in r.promises] == [(CREDIT, 20.0, "Apply $20 credit (promised on chat, 2026-12-14)")]


def test_llm_quote_that_the_customer_never_said_is_dropped():
    r = t.check_llm_reading(_h(ANGRY_MIDDLE), {"start": "none", "peak": "high", "end": "none",
                                                "peak_quote": "I'm really sorry."})   # the agent's words
    assert r.peak == "none" and r.quote is None and "quote not found" in r.dropped[0]


def test_llm_label_outside_the_list_becomes_none():
    r = t.check_llm_reading(_h(ANGRY_MIDDLE), {"start": "FURIOUS", "peak": "none", "end": "none"})
    assert r.arc == ("none", "none", "none") and "not one of" in r.dropped[0]


def test_peak_is_never_below_start_or_end():
    r = t.check_llm_reading(_h(ANGRY_MIDDLE), {"start": "none", "peak": "mild", "end": "high",
                                                "peak_quote": "Honestly, this is ridiculous."})
    assert r.peak == "high" and r.arc == ("none", "high", "high")


def test_llm_credit_with_an_amount_not_in_the_quote_is_dropped():
    r = t.check_llm_reading(_h(ANGRY_MIDDLE), {"peak": "none", "promises": [
        {"kind": "credit", "amount": 50, "quote": "I'll add a $20 credit to your account."}]})
    assert r.promises == [] and "amount 50 not in the quote" in r.dropped[0]


def test_llm_promise_with_an_invented_quote_is_dropped():
    r = t.check_llm_reading(_h(ANGRY_MIDDLE), {"promises": [
        {"kind": "credit", "amount": 20, "quote": "We will give you a $20 credit."}]})
    assert r.promises == [] and "quote not in the transcript" in r.dropped[0]


def test_llm_conditional_replacement_gets_its_due_date_from_code():
    text = "Agent: If it still hasn't arrived in 3 days, we'll send you a replacement by express."
    r = t.check_llm_reading(_h(text), {"promises": [
        {"kind": "replacement_if_not_delivered", "within_days": 3,
         "quote": "If it still hasn't arrived in 3 days, we'll send you a replacement by express."}]})
    assert r.promises[0].kind == REPLACEMENT_IF_LATE and r.promises[0].due_on == "2026-12-17"


def test_llm_other_promise_kinds_are_ignored():
    r = t.check_llm_reading(_h(ANGRY_MIDDLE), {"promises": [
        {"kind": "callback", "quote": "Fine. Thanks for sorting it."}]})
    assert r.promises == [] and r.dropped == []


def test_each_caller_gets_its_own_copy():
    a, b = t.read(_h(ANGRY_MIDDLE)), t.read(_h(ANGRY_MIDDLE))
    a.promises[0].id = 99                                  # what record_promise does
    assert b.promises[0].id is None and t.read(_h(ANGRY_MIDDLE)).promises[0].id is None
