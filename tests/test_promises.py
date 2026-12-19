"""Typed promises: from the promises table and from transcripts (offline patterns)."""
from datetime import date

import pytest

from kintsugi import agent, database as db, memory, tools
from kintsugi import promises as pr
from kintsugi.promises import CALLBACK, CREDIT, OTHER, REPLACEMENT_IF_LATE, TEAM_FOLLOW_UP, Promise


def _ctx(cid, order_id, with_transcripts=True):
    ctx = agent.build_context({"customer_id": cid, "order_id": order_id})
    agent.read_history(ctx, memory.WorkingMemory({"id": 0, "customer_id": cid}), with_transcripts)
    return ctx


def _h(transcript, channel="chat", order_id="O1", day="2026-12-10"):
    return {"transcript": transcript, "channel": channel, "order_id": order_id, "created_at": f"{day}T10:00"}


# ---------- reading the promises table ----------
@pytest.mark.parametrize("row, kind, amount", [
    ({"promise": "Supervisor callback within 24h", "due_on": "2026-12-11"}, CALLBACK, None),
    ({"promise": "Callback by senior agent before Sun 20 Dec, 10:00", "due_on": "2026-12-20"}, CALLBACK, None),
    ({"promise": "Apply $10 credit (promised on call, 2026-12-13)", "due_on": None}, CREDIT, 10.0),
    ({"promise": "Express replacement if not delivered within 3 days", "due_on": "2026-12-18"}, REPLACEMENT_IF_LATE, None),
    ({"promise": "Send a gift card", "due_on": None}, OTHER, None),
    ({"promise": "anything", "due_on": None, "kind": CALLBACK}, CALLBACK, None),     # a stored kind wins
])
def test_from_row(row, kind, amount):
    p = pr.from_row({"id": 1, **row})
    assert (p.kind, p.amount, p.id) == (kind, amount, 1)


def test_due_and_overdue():
    p = Promise(CALLBACK, "x", due_on="2026-12-19")
    assert p.due(date(2026, 12, 19)) and not p.overdue(date(2026, 12, 19))
    assert p.overdue(date(2026, 12, 20))
    assert not Promise(CREDIT, "x").due(date(2026, 12, 19))


# ---------- offline transcript patterns ----------
def test_credit_promise_keeps_the_agents_words():
    found = pr.find_in_transcript(_h("Customer: hi\nAgent: To make up for it, I'll add a $10 credit to your account."))
    assert [(p.kind, p.amount, p.text) for p in found] == [(CREDIT, 10.0, "Apply $10 credit (promised on chat, 2026-12-10)")]
    assert found[0].quote == "To make up for it, I'll add a $10 credit to your account."
    assert found[0].source == "chat transcript" and found[0].order_id == "O1"


def test_conditional_replacement_across_line_breaks():
    found = pr.find_in_transcript(_h("If it still hasn't arrived\nin 3 days, we'll send you a replacement by express.",
                                     channel="email"))
    assert found[0].kind == REPLACEMENT_IF_LATE and found[0].due_on == "2026-12-13"


def test_team_follow_up():
    found = pr.find_in_transcript(_h("Agent: That's on us. I'll pass the missing delay notice to our logistics team."))
    assert found[0].kind == TEAM_FOLLOW_UP and found[0].team == "Logistics"
    assert found[0].quote == "That's on us. I'll pass the missing delay notice to our logistics team."


@pytest.mark.parametrize("text", ["Agent: a credit may be possible", "Agent: we'll look into it", ""])
def test_no_promise(text):
    assert pr.find_in_transcript(_h(text)) == []


def test_unrecorded_skips_recorded_team_and_other_orders():
    found = [Promise(CREDIT, "A", amount=10), Promise(CREDIT, "B", amount=5), Promise(TEAM_FOLLOW_UP, "C"),
             Promise(REPLACEMENT_IF_LATE, "D", order_id="O2"), Promise(REPLACEMENT_IF_LATE, "E", order_id="O1"),
             Promise(CREDIT, "A", amount=10)]
    assert [p.text for p in pr.unrecorded(found, {"B"}, "O1")] == ["A", "E"]


# ---------- on the seed data, through the agent's read_history ----------
def test_marcus_promised_credit_is_found_in_the_call():
    ctx = _ctx("C002", "O1002")
    assert [p.text for p in ctx["transcript_promises"]] == ["Apply $10 credit (promised on call, 2026-12-13)"]
    assert ctx["promises"] == ctx["transcript_promises"]          # no open rows for Marcus


def test_aisha_conditional_replacement_gets_a_due_date():
    rep = [p for p in _ctx("C005", "O1005")["promises"] if p.kind == REPLACEMENT_IF_LATE]
    assert len(rep) == 1 and rep[0].due_on == "2026-12-18"        # email 4 days ago + 3 days


def test_a_recorded_promise_is_not_found_again():
    p = _ctx("C002", "O1002")["transcript_promises"][0]
    tools.record_promise("C002", p, kept=True)
    assert _ctx("C002", "O1002")["transcript_promises"] == []


def test_rules_baseline_reads_no_transcripts():
    ctx = _ctx("C002", "O1002", with_transcripts=False)
    assert ctx["transcript_promises"] == [] and ctx["readings"] == []


def test_open_rows_become_typed_promises():
    ctx = _ctx("C004", "O1004")
    assert [(p.kind, p.text) for p in ctx["promises"]] == [(CALLBACK, "Supervisor callback within 24h")]
    assert ctx["repeat_contacts"] == 2 and db.get_customer("C004")["tier"] == "Gold"
