"""Reading free-text transcripts for promises an agent made (credits, conditional express replacements)."""
from kintsugi import agent, database as db, tools


def _ctx(cid, order_id):
    ev = {"customer_id": cid, "order_id": order_id}
    return agent.build_context(ev)


def test_marcus_promised_credit_is_found_in_the_call():
    found = agent.promises_in_transcripts(_ctx("C002", "O1002"))
    credits = [p for p in found if "credit" in p["promise"]]
    assert len(credits) == 1 and credits[0]["promise"].startswith("Apply $10 credit (promised on call")
    assert credits[0]["source"] == "call transcript" and credits[0]["id"] is None


def test_conditional_replacement_gets_a_due_date():
    found = agent.promises_in_transcripts(_ctx("C005", "O1005"))
    rep = [p for p in found if p["promise"].startswith("Express replacement")]
    assert len(rep) == 1
    assert rep[0]["due_on"] == "2026-12-18"        # email 4 days ago + 3 days


def test_a_recorded_promise_is_not_found_again():
    ctx = _ctx("C002", "O1002")
    p = agent.promises_in_transcripts(ctx)[0]
    tools.record_promise("C002", p, kept=True)
    assert agent.promises_in_transcripts(_ctx("C002", "O1002")) == []


def test_promise_regex_wording():
    assert agent.PROMISE_RX.findall("Agent: I'll add a $10 credit to your account.") == ["10"]
    assert agent.PROMISE_RX.findall("Agent: we will apply $12.50 credit") == ["12.50"]
    assert agent.PROMISE_RX.findall("Agent: a credit may be possible") == []


def test_build_context_counts_repeat_contacts_on_the_same_order():
    ctx = _ctx("C004", "O1004")
    assert ctx["repeat_contacts"] == 2 and ctx["order_facts"]["order_id"] == "O1004"
    assert [p["promise"] for p in ctx["open_promises"]] == ["Supervisor callback within 24h"]
    assert db.get_customer("C004")["tier"] == ctx["customer"]["tier"] == "Gold"
