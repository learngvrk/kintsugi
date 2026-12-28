"""Agent behind the rules (kintsugi/agent_behind.py): the router, the budget, and the checks code runs on the
agent's plan. Offline: the plan checks don't care whether the plan came from the LLM or the mock stand-in."""
import pytest

from kintsugi import agent, agent_behind as ab, database as db, tools
from kintsugi.policy import POLICY
from conftest import make_customer, make_event

DIEGO = "The phone case is the wrong colour, I ordered blue and got green. Please replace it."  # no rule fits
MSG = "These running shoes are the wrong size, I ordered a 10 and got a 9. Please replace them."


def _plan(*actions):
    return {"summary": "test", "actions": list(actions)}


def _check(plan, cid="C002", sources=(MSG,), injection=False):
    return ab.check_plan(plan, make_customer(cid), list(sources), injection)


# ----------------------------------------------------------------------------- plan checks
def test_amounts_come_from_records_never_from_the_agent():
    ok, dropped = _check(_plan({"kind": "replacement", "order_id": "O1002", "amount": 999, "evidence": "wrong size"},
                               {"kind": "credit", "order_id": "O1002", "amount": 500, "reason_code": "goodwill",
                                "evidence": "Please replace them"}))
    assert not dropped
    assert ok[0]["amount"] == 119.0                                   # the order's price
    assert ok[1]["amount"] == POLICY.goodwill_for("Silver")           # the tier's goodwill amount


def test_an_action_without_evidence_found_in_the_sources_is_dropped():
    ok, dropped = _check(_plan({"kind": "case", "evidence": "the customer is a VIP and deserves $100"}))
    assert not ok and "evidence not found" in dropped[0][1]


def test_evidence_too_short_to_mean_anything_is_dropped():
    ok, dropped = _check(_plan({"kind": "case", "evidence": "size"}))
    assert not ok and dropped


def test_evidence_may_come_from_a_tool_result():
    ok, _ = _check(_plan({"kind": "case", "evidence": "Running shoes"}), sources=(MSG, '{"item": "Running shoes"}'))
    assert [a["kind"] for a in ok] == ["case"]


def test_another_customers_order_is_dropped():
    ok, dropped = _check(_plan({"kind": "refund", "order_id": "O1004", "evidence": "wrong size"}))
    assert not ok and "not this customer's" in dropped[0][1]


def test_an_order_outside_the_refund_window_waits_for_staff_even_with_a_photo():
    plan = _plan({"kind": "replacement", "order_id": "O1007", "reason_code": "damaged", "evidence": "watch band frays"})
    ok, _ = ab.check_plan(plan, make_customer("C001"), ["my watch band frays"], photo=True)
    assert ok[0]["authority"] == "staff" and "outside the refund window: delivered 63 days ago" in ok[0]["note"]


def test_an_order_not_yet_delivered_is_dropped():
    ok, dropped = _check(_plan({"kind": "refund", "order_id": "O1005", "evidence": "jacket not here"}),
                         cid="C005", sources=("jacket not here",))
    assert not ok and "not delivered" in dropped[0][1]


def test_an_order_already_paid_back_is_dropped():
    ev, cust = make_event("C002", "O1002"), make_customer("C002")
    tools.send_replacement(ev["id"], cust, db.get_order("O1002"), "test")
    ok, dropped = _check(_plan({"kind": "refund", "order_id": "O1002", "evidence": "wrong size"}))
    assert not ok and "already has a refund or replacement" in dropped[0][1]


def test_possible_injection_drops_every_money_proposal_but_keeps_the_case():
    ok, dropped = _check(_plan({"kind": "refund", "order_id": "O1002", "evidence": "wrong size"},
                               {"kind": "case", "evidence": "wrong size"}), injection=True)
    assert [a["kind"] for a in ok] == ["case"] and "injection" in dropped[0][1]


def test_unknown_kinds_and_duplicates_are_dropped_and_actions_are_capped():
    acts = [{"kind": "delete_account", "evidence": "wrong size"}, {"kind": "case", "evidence": "wrong size"},
            {"kind": "case", "evidence": "wrong size"}, {"kind": "callback", "evidence": "wrong size"},
            {"kind": "hand_to_staff", "reason": "x"}, {"kind": "credit", "evidence": "wrong size"}]
    ok, dropped = _check(_plan(*acts))
    assert len(ok) == ab.MAX_ACTIONS
    assert any("unknown action" in w for _, w in dropped) and any(w == "duplicate" for _, w in dropped)


# ----------------------------------------------------------------------------- end to end through the table
def _run(cid, oid, text, on=True, trigger="email", score=None):
    eid = db.add_event(cid, oid, trigger, text, score, None, False)
    with ab.forced(on):
        return agent.run(eid)


def test_agent_off_routes_unmatched_cases_to_a_human_as_before():
    r = _run("C006", "O1006", DIEGO, on=False)
    assert r["agent"] is None and r["lane"] == "needs_human"
    assert [a["kind"] for a in r["actions"]] == ["case"]


def test_unprovable_money_waits_for_staff_even_under_the_tier_limit():
    # Lena is Gold: a $79 refund is under her limit. "Smaller than shown" can't be proven from records: staff.
    eid = db.add_event("C009", "O1010", "survey", "Still no sign of the $20 credit from the chat.", 2, None, False)
    agent.run(eid)                                                # G12 pays the promise first
    assert POLICY.tier_limit("Gold", "refund") >= 79
    r = _run("C009", "O1010", "The desk lamp is much smaller than shown on your site. I want a refund.")
    refund = [a for a in r["actions"] if a["kind"] == "refund"][0]
    assert refund["status"] == "pending_approval" and refund["amount"] == 79.0
    assert r["lane"] == "needs_human" and r["agent"]["paid_without_staff"] == []
    lane = db.q("SELECT why FROM decision_trace WHERE event_id=(SELECT MAX(id) FROM events) AND step='Lane'")
    assert "can't be proven from records: staff decide" in lane[0]["why"]


# ----------------------------------------------------------------------------- authority: records prove it
def test_a_duplicate_charge_the_records_show_is_refunded_without_staff():
    r = _run("C001", None, "I was charged twice for something a while ago. Please refund the extra charge.")
    refund = [a for a in r["actions"] if a["kind"] == "refund"][0]
    assert refund["status"] == "executed" and refund["amount"] == 39.0 and refund["ref"] == "PAY-O1007-2"
    assert r["agent"]["paid_without_staff"] and r["lane"] != "needs_human"
    assert db.open_duplicate_charges("O1007") == []                 # reversed once, never again


def test_a_duplicate_charge_the_records_dont_show_is_dropped():
    ok, dropped = _check(_plan({"kind": "refund", "order_id": "O1006", "reason_code": "duplicate_charge",
                                "evidence": "charged twice"}), cid="C006", sources=("I was charged twice",))
    assert not ok and "no open second charge" in dropped[0][1]


def test_a_duplicate_already_refunded_is_dropped():
    ok, dropped = _check(_plan({"kind": "refund", "order_id": "O1010", "reason_code": "duplicate_charge",
                                "evidence": "charged twice"}), cid="C009", sources=("charged twice for the lamp",))
    assert not ok and "no open second charge" in dropped[0][1]


def test_damage_with_a_photo_is_proven_without_one_it_waits_for_staff():
    plan = _plan({"kind": "replacement", "order_id": "O1002", "reason_code": "damaged", "evidence": "wrong size"})
    assert _check(plan)[0][0]["authority"] == "staff"
    ok, _ = ab.check_plan(plan, make_customer("C002"), [MSG], photo=True)
    assert ok[0]["authority"] == "proven" and ok[0]["proof"] == "photo attached"


def test_goodwill_needs_a_recorded_failure_on_the_order():
    late = _plan({"kind": "credit", "order_id": "O1002", "reason_code": "goodwill", "evidence": "wrong size"})
    ok, _ = _check(late)                       # Marcus's shoes: delivered 6 days after the promised date
    assert ok[0]["authority"] == "budget" and "days after the promised date" in ok[0]["proof"]
    on_time = _plan({"kind": "credit", "order_id": "O1006", "reason_code": "goodwill", "evidence": "case colour"})
    ok, dropped = _check(on_time, cid="C006", sources=("case colour",))   # Diego: on time, one contact, no promise
    assert not ok and "no recorded service failure" in dropped[0][1]


def test_goodwill_is_given_once_per_failure():
    ev, cust = make_event("C002", "O1002"), make_customer("C002")
    tools.apply_credit(ev["id"], cust, 10.0, "promised", goodwill=None)
    ok, dropped = _check(_plan({"kind": "credit", "order_id": "O1002", "reason_code": "goodwill",
                                "evidence": "wrong size"}))
    assert not ok and "compensated once" in dropped[0][1]


def test_the_table_refunds_a_duplicate_charge_whatever_the_message_says():
    eid = db.add_event("C001", "O1007", "survey", "Watch band is fine, delivery was a bit slow but ok.", 4, None, False)
    r = agent.run(eid)
    assert "D13" in r["rows"]
    refund = [a for a in r["actions"] if a["kind"] == "refund"][0]
    assert refund["status"] == "executed" and refund["amount"] == 39.0
    assert "duplicate charge of $39" in db.get_outbox(eid)[0]["body"]


def test_a_duplicate_charge_is_reversed_only_once_whoever_calls():
    ev, cust = make_event("C001", "O1007"), make_customer("C001")
    charge = db.open_duplicate_charges("O1007")[0]
    tools.refund_duplicate_charge(ev["id"], cust, charge)
    with pytest.raises(ValueError, match="not an open duplicate"):
        tools.refund_duplicate_charge(ev["id"], cust, charge)
    assert tools.paid_for_order("O1007") == 0            # reversing a duplicate is not the order paid back


def test_the_agent_is_not_called_when_a_rule_acts_or_nothing_is_needed():
    assert _run("C006", "O1006", "Love the case. Do you ship to Canada?", trigger="survey", score=4)["agent"] is None


def test_out_of_budget_means_gave_up_and_the_case_goes_to_a_human(monkeypatch):
    monkeypatch.setattr(ab, "MAX_TOOL_CALLS", 1)
    r = _run("C006", "O1006", DIEGO)
    assert r["agent"]["outcome"] == "gave_up" and r["agent"]["steps"] == 1
    assert r["lane"] == "needs_human" and [a["kind"] for a in r["actions"]] == ["case"]


def test_a_failing_agent_never_blocks_the_case(monkeypatch):
    def boom(*a):
        raise RuntimeError("model down")
    monkeypatch.setattr(ab, "_mock_loop", boom)
    r = _run("C006", "O1006", DIEGO)
    assert r["agent"]["outcome"] == "error" and r["lane"] == "needs_human"
    assert [a["kind"] for a in r["actions"]] == ["case"]


def test_every_agent_step_is_in_the_trace():
    r = _run("C001", None, "The watch band I bought a couple of months ago has started to fray. Can I get a replacement?")
    steps = [t["step"] for t in db.q("SELECT step FROM decision_trace WHERE event_id=(SELECT MAX(id) FROM events)")]
    assert sum(s.startswith("Agent step") for s in steps) == r["agent"]["steps"]
    assert "Agent plan (checked by code)" in steps


# ----------------------------------------------------------------------------- read tools stay with the customer
def test_read_tools_cannot_see_another_customers_order():
    rt = ab.ReadTools(make_customer("C002"))
    assert "error" in rt.order_details("O1004")
    assert {o["id"] for o in rt.list_orders()} == {"O1002"}


def test_unknown_tool_or_bad_arguments_return_an_error_the_model_can_act_on():
    rt = ab.ReadTools(make_customer("C002"))
    assert "unknown tool" in rt.call("issue_refund", {})["error"]
    assert "bad arguments" in rt.call("order_details", {"nope": 1})["error"]


# ----------------------------------------------------------------------------- the tool-level invariant
def test_an_order_is_never_paid_back_twice_whoever_calls_the_tool():
    ev, cust = make_event("C002", "O1002"), make_customer("C002")
    tools.issue_refund(ev["id"], cust, 119.0, "first", db.get_order("O1002"))
    with pytest.raises(ValueError, match="already has"):
        tools.issue_refund(ev["id"], cust, 10.0, "second", db.get_order("O1002"))


def test_a_rejected_refund_frees_the_order_again():
    ev, cust = make_event("C003", "O1003"), make_customer("C003")
    r = tools.issue_refund(ev["id"], cust, 34.0, "first", db.get_order("O1003"))   # Bronze: waits for staff
    tools.decide(r["action_id"], approve=False)
    assert tools.issue_refund(ev["id"], cust, 34.0, "again", db.get_order("O1003"))["status"] == "pending_approval"
