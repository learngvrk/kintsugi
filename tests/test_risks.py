"""Risks (the closed question) and the caution fix (failure class 7).

Risks: the LLM answers one question with a fixed list of topics (rules/policy.yaml risks:), quoting the customer;
code checks the quote and applies the effect inside the money tools, so no path can skip it. A disputed charge in
the billing records holds money even when the customer says nothing.
Caution: a request for a person must leave something for the person to decide. When every action was proven and
is done, or the records already answer the claim, the request is dropped and logged."""
import pytest
import yaml

from kintsugi import agent, agent_behind as ab, database as db, emails, policy, signals, tools, workflow
from conftest import make_customer, make_event

DISPUTE = "The glass vase arrived cracked, photo attached. I've already disputed the charge with my bank."


# ----------------------------------------------------------------------------- the closed question
def test_none_must_be_answered_and_unknown_topics_still_reach_staff():
    assert signals.check_risks([{"topic": "none"}]) == [{"topic": "none", "quote": ""}]
    assert signals.check_risks(None) == [{"topic": "unanswered", "quote": ""}]     # a missing answer is not "none"
    assert signals.check_risks([{"topic": "aliens", "quote": "x"}])[0]["topic"] == "other_concern"


def test_the_mock_finds_a_dispute_and_quotes_the_sentence():
    r = signals.mock_risks(DISPUTE)
    assert r == [{"topic": "payment_dispute", "quote": "I've already disputed the charge with my bank."}]
    assert signals.mock_risks("Love it, thanks!") == [{"topic": "none", "quote": ""}]


def test_a_risk_without_the_customers_words_is_dropped():
    kept, dropped = workflow.ground_risks([{"topic": "legal_threat", "quote": "I will sue you"},
                                           {"topic": "payment_dispute", "quote": "disputed the charge with my bank"}],
                                          [DISPUTE])
    assert [r["topic"] for r in kept] == ["payment_dispute"] and [r["topic"] for r in dropped] == ["legal_threat"]


def test_topics_are_information_only_and_from_a_fixed_list():
    out = signals.check({"sentiment": "negative", "urgency": "low", "churn_risk": "low",
                         "topics": ["delivery", "weather"], "risks": [{"topic": "none"}]}, None or __import__(
                             "datetime").date(2026, 12, 19))
    assert out["topics"] == ["delivery", "other"]


def test_a_risk_effect_must_be_known(tmp_path):
    from kintsugi import risk_config
    raw = yaml.safe_load(risk_config.PATH.read_text())
    raw["risks"]["legal_threat"]["effect"] = "ignore"
    f = tmp_path / "risks.yaml"
    f.write_text(yaml.safe_dump(raw))
    with pytest.raises(ValueError, match="effect must be one of"):
        risk_config.load(f)


def test_the_config_is_read_again_when_it_changes(tmp_path):
    """Ranjith, 23 Dec: topics, risks and the threshold live in config, read when the code runs."""
    import os
    from kintsugi import risk_config
    f = tmp_path / "risks.yaml"
    raw = yaml.safe_load(risk_config.PATH.read_text())
    f.write_text(yaml.safe_dump(raw))
    assert risk_config.load(f).threshold == raw["confidence_threshold"]
    raw["confidence_threshold"] = 0.9
    raw["topics"]["returns"] = {"definition": "sending an item back", "mock_words": ["return"]}
    f.write_text(yaml.safe_dump(raw))
    os.utime(f, (1, 2))                                   # a new modification time, as an edit would give
    cfg = risk_config.load(f)
    assert cfg.threshold == 0.9 and "returns" in cfg.topics and "returns (sending" in cfg.topic_list()

# ----------------------------------------------------------------------------- holds inside the money tools
def test_a_disputed_charge_in_the_records_holds_every_money_tool():
    ev, cust, order = make_event("C003", "O1011"), make_customer("C003"), db.get_order("O1011")
    results = [tools.issue_refund(ev["id"], cust, 24.0, "t", order),
               tools.send_replacement(ev["id"], cust, order, "t"),
               tools.apply_credit(ev["id"], cust, 5.0, "promised", goodwill=None, order=order),
               tools.apply_credit(ev["id"], cust, 5.0, "goodwill", goodwill={"scope": "account"}, order=order)]
    assert {r["status"] for r in results} == {"held"} and {r["topic"] for r in results} == {"payment_dispute"}
    assert not db.get_actions(event_id=ev["id"])
    assert not db.q("SELECT * FROM refunds WHERE order_id='O1011'")      # nothing written anywhere


def test_a_stated_dispute_holds_the_order_for_later_cases_too():
    first, cust = make_event("C003", "O1012"), make_customer("C003")
    db.add_hold(first["id"], "C003", "O1012", "hold", "payment_dispute", "disputed the charge")
    later = make_event("C003", "O1012")
    assert tools.issue_refund(later["id"], cust, 10.0, "t", db.get_order("O1012"))["status"] == "held"


def test_an_approval_risk_makes_money_wait_for_staff_in_its_own_case_only():
    ev, cust, order = make_event("C003", "O1013"), make_customer("C003"), db.get_order("O1013")
    db.add_hold(ev["id"], "C003", "O1013", "approval", "legal_threat", "trading standards")
    r = tools.issue_refund(ev["id"], cust, 18.0, "t", order)
    assert r["status"] == "pending_approval" and r["held_by"] == "legal_threat"
    tools.decide(r["action_id"], False)
    other = make_event("C003", "O1013")
    assert tools.issue_refund(other["id"], cust, 18.0, "t", order)["status"] == "executed"


def test_the_table_case_with_a_stated_dispute_pays_nothing_and_tells_order_to_cash():
    eid = db.add_event("C003", "O1012", "email", DISPUTE + " Please send a replacement.", None, None, True)
    r = agent.run(eid)
    assert not [a for a in r["actions"] if a["kind"] != "case" and a["status"] == "executed"]   # no money out
    assert r["lane"] == "needs_human"
    case = db.q("SELECT * FROM cases WHERE event_id=? AND team='Order to Cash'", (eid,))
    assert case and "disputed the charge" in case[0]["summary"]
    assert "aren't refunded twice" in db.get_outbox(eid)[0]["body"]


def test_a_dispute_only_in_the_records_is_explained_without_putting_words_in_the_customers_mouth():
    eid = db.add_event("C003", "O1011", "email", "The tablecloth arrived damaged. Photo attached, refund please.",
                       None, None, True)
    agent.run(eid)
    body = db.get_outbox(eid)[0]["body"]
    assert "Our records show a dispute" in body and "You mentioned" not in body


def test_the_agent_cannot_pay_on_a_held_order(monkeypatch):
    plan = {"summary": "s", "actions": [{"kind": "refund", "order_id": "O1012", "reason_code": "damaged",
                                         "evidence": "arrived cracked"}]}
    monkeypatch.setattr(ab, "_mock_loop", lambda run, rt, text: ab.Outcome("plan", plan))
    db.add_hold(None, "C003", "O1012", "hold", "payment_dispute", "disputed the charge")
    eid = db.add_event("C003", None, "email", "The vase arrived cracked, photo attached. Please refund it.", None, None, True)
    with ab.forced(True):
        r = agent.run(eid)
    assert not [a for a in r["actions"] if a["kind"] == "refund"] and r["lane"] == "needs_human"


# ----------------------------------------------------------------------------- caution fix (failure class 7)
def test_a_staff_request_after_a_proven_refund_is_dropped(monkeypatch):
    """Live 23 Dec, case 1: the $39 duplicate was proven and paid, and the agent also asked staff to 'verify refund
    processing'. Nothing was left to decide, so the case now closes."""
    plan = {"summary": "s", "actions": [
        {"kind": "refund", "order_id": "O1007", "reason_code": "duplicate_charge", "evidence": "charged twice"},
        {"kind": "hand_to_staff", "reason": "verify refund processing"}]}
    monkeypatch.setattr(ab, "_mock_loop", lambda run, rt, text: ab.Outcome("plan", plan))
    eid = db.add_event("C001", None, "email", "I was charged twice for something. Please refund the extra charge.", None, None, False)
    with ab.forced(True):
        r = agent.run(eid)
    assert r["lane"] == "auto_resolved" and [a["kind"] for a in r["actions"]] == ["refund"]
    assert any(t["step"] == "Agent: staff request dropped" for t in db.q(
        "SELECT step FROM decision_trace WHERE event_id=?", (eid,)))


def test_a_claim_the_records_settle_is_answered_not_sent_to_staff(monkeypatch):
    """Live 23 Dec, case 2: the duplicate was already refunded; the agent asked staff to 'confirm the refund was
    processed'. The records answer it, so the customer is told when it was refunded."""
    first = db.add_event("C001", None, "email", "I was charged twice for something. Please refund the extra charge.", None, None, False)
    with ab.forced(True):
        agent.run(first)                                      # the mock agent refunds PAY-O1007-2
    plan = {"summary": "s", "actions": [{"kind": "hand_to_staff", "reason_code": "duplicate_charge",
                                         "reason": "confirm the refund was processed"}]}
    monkeypatch.setattr(ab, "_mock_loop", lambda run, rt, text: ab.Outcome("plan", plan))
    again = db.add_event("C001", None, "email", "I was charged twice for something. Please refund the extra charge.", None, None, False)
    with ab.forced(True):
        r = agent.run(again)
    assert r["lane"] == "auto_resolved" and r["actions"] == []
    assert "already refunded ($39" in db.get_outbox(again)[0]["body"]


def test_a_staff_request_still_stands_when_something_is_open(monkeypatch):
    plan = {"summary": "s", "actions": [{"kind": "hand_to_staff", "reason": "could not tell which order"}]}
    monkeypatch.setattr(ab, "_mock_loop", lambda run, rt, text: ab.Outcome("plan", plan))
    eid = db.add_event("C001", None, "email", "Something is wrong with my order, I want a refund.", None, None, False)
    with ab.forced(True):
        assert agent.run(eid)["lane"] == "needs_human"


def test_the_agent_can_raise_a_risk_and_it_holds_its_own_money(monkeypatch):
    plan = {"summary": "s", "actions": [
        {"kind": "hand_to_staff", "reason_code": "payment_dispute", "order_id": "O1013",
         "evidence": "I disputed the payment with my bank"},
        {"kind": "refund", "order_id": "O1013", "reason_code": "damaged", "evidence": "arrived damaged"}]}
    monkeypatch.setattr(ab, "_mock_loop", lambda run, rt, text: ab.Outcome("plan", plan))
    eid = db.add_event("C003", None, "email", "The runner arrived damaged, photo attached; I disputed the payment "
                       "with my bank anyway. Please refund it.", None, None, True)
    with ab.forced(True):
        r = agent.run(eid)
    assert not [a for a in r["actions"] if a["kind"] == "refund" and a["status"] == "executed"]
    assert db.q("SELECT * FROM cases WHERE event_id=? AND team='Order to Cash'", (eid,))


class _WM:
    def __init__(self):
        self.steps = []

    def note(self, step, detail, why=None, data=None):
        self.steps.append(step)


def test_the_judge_cannot_send_a_closed_case_to_a_person_but_can_raise_a_risk():
    ev, ctx = make_event("C001", "O1001"), {"customer": db.get_customer("C001")}
    plan = workflow.Plan()
    plan.add(tools.send_replacement(ev["id"], ctx["customer"], db.get_order("O1001"), "t"))
    j = {**workflow.JUDGE_DEFAULT, "human_review": True, "reason": "check the replacement shipped"}
    workflow.apply_judgment(ev, ctx, plan, j, _WM())
    assert not plan.human_reasons and plan.notes["caution_dropped"]
    j = {**j, "review_topic": "safety", "evidence": "the charger burned my hand"}
    workflow.apply_judgment(ev, ctx, plan, j, _WM())
    assert plan.human_reasons and "safety" in plan.rows[-1]
    assert emails.risk_lines(plan) and "stop using the item" in emails.risk_lines(plan)[0]


def test_a_settled_claim_is_recognised_from_the_records_the_agent_cites(monkeypatch):
    """Live 23 Dec (after PR 38): the agent's summary said refund KIN-1 was already issued, but its staff request
    carried no reason code. The check reads the record it cites, so the case still closes with the refund date."""
    first = db.add_event("C001", None, "email", "I was charged twice. Please refund the extra charge.", None, None,
                         False)
    with ab.forced(True):
        agent.run(first)
    ref = db.q("SELECT id FROM customer_transactions WHERE reverses='PAY-O1007-2'")[0]["id"]
    plan = {"summary": f"Order O1007 shows two charges of $39 and a refund of $39 ({ref}) already issued. No "
                       "unresolved duplicate charges exist.",
            "actions": [{"kind": "hand_to_staff", "reason": "inform the customer the extra charge was refunded",
                         "evidence": "two identical charges"}]}
    monkeypatch.setattr(ab, "_mock_loop", lambda run, rt, text: ab.Outcome("plan", plan))
    again = db.add_event("C001", None, "email", "I was charged twice. Please refund the extra charge.", None, None,
                         False)
    with ab.forced(True):
        r = agent.run(again)
    assert r["lane"] == "auto_resolved" and r["actions"] == []
    assert "already refunded ($39" in db.get_outbox(again)[0]["body"]


def test_an_uncited_staff_request_still_stands_for_a_customer_with_an_old_refund(monkeypatch):
    first = db.add_event("C001", None, "email", "I was charged twice. Please refund the extra charge.", None, None,
                         False)
    with ab.forced(True):
        agent.run(first)
    plan = {"summary": "Can't tell which order the customer means.",
            "actions": [{"kind": "hand_to_staff", "reason_code": "unclear_order", "reason": "which order?"}]}
    monkeypatch.setattr(ab, "_mock_loop", lambda run, rt, text: ab.Outcome("plan", plan))
    eid = db.add_event("C001", None, "email", "Something is wrong with my order, I want a refund.", None, None, False)
    with ab.forced(True):
        assert agent.run(eid)["lane"] == "needs_human"


# ----------------------------------------------------------------------------- live 23 Dec, after PR 39 (reset data)
LIVE_MSG = "I was charged twice for something a while ago. Please refund the extra charge."


def test_charged_twice_labelled_a_dispute_fails_the_meaning_check():
    """The live LLM answered payment_dispute quoting "I was charged twice for something a while ago." The quote is
    real; the meaning check (offline stand-in here) says it is not a dispute, so it is dropped with the reason."""
    kept, dropped = workflow.ground_risks([{"topic": "payment_dispute",
                                            "quote": "I was charged twice for something a while ago."}], [LIVE_MSG])
    assert kept == [] and "does not mean payment_dispute" in dropped[0]["why"]


def test_the_threshold_comes_from_the_config(monkeypatch):
    from kintsugi import risk_config
    cfg = risk_config.load()
    monkeypatch.setattr(risk_config, "load", lambda path=None: risk_config.RiskConfig(0.95, cfg.topics, cfg.risks))
    c = workflow.confirm_risk("payment_dispute", "I've disputed it with my bank", "I've disputed it with my bank")
    assert not c["ok"] and c["confidence"] == 0.9      # the offline stand-in's 0.9 is below 0.95


def test_the_agents_evidence_may_join_a_message_line_and_a_record():
    sources = [LIVE_MSG, '{"open_duplicate_charges": ["PAY-O1007-2"]}']
    assert ab.grounded('I was charged twice for something a while ago.\n"open_duplicate_charges": ["PAY-O1007-2"]',
                       sources)
    assert not ab.grounded("I was never charged at all\nnothing here either", sources)


def test_priyas_live_case_after_a_reset_refunds_the_duplicate_once_without_staff(monkeypatch):
    plan = {"summary": "Order O1007 shows two captured charges of $39, open duplicate PAY-O1007-2. Refund it.",
            "actions": [{"kind": "refund", "reason_code": "duplicate_charge", "order_id": "O1007",
                         "evidence": 'I was charged twice for something a while ago.\n"open_duplicate_charges": '
                                     '["PAY-O1007-2"]'}]}
    monkeypatch.setattr(ab, "_mock_loop", lambda run, rt, text: ab.Outcome("plan", plan))
    eid = db.add_event("C001", None, "email", LIVE_MSG, None, None, False)
    with ab.forced(True):
        r = agent.run(eid)
    assert [a["kind"] for a in r["actions"]] == ["refund"] and r["lane"] == "auto_resolved"
    assert "dispute" not in db.get_outbox(eid)[0]["body"]


def test_one_case_per_risk_even_when_the_first_read_and_the_judge_both_raise_it():
    ev, ctx = make_event("C003", "O1012"), {"customer": db.get_customer("C003")}
    plan = workflow.Plan()
    r = [{"topic": "payment_dispute", "quote": "I disputed it with my bank"}]
    workflow.apply_risks(ev, ctx, plan, r, _WM())
    workflow.apply_risks(ev, ctx, plan, r, _WM())
    assert len(db.q("SELECT * FROM cases WHERE event_id=? AND team='Order to Cash'", (ev["id"],))) == 1


def test_no_risk_or_topic_name_is_written_in_the_prompts():
    from kintsugi import prompts, risk_config
    raw = prompts.SIGNALS_PROMPT + prompts.JUDGE_PROMPT + ab.AGENT_PROMPT
    ids = [n for n in list(risk_config.load().risks) + list(risk_config.load().topics) if "_" in n]
    for name in ids:                                  # the identifiers (plain words like "safety" may appear in prose)
        assert name not in raw.replace('"legal_threat"', ""), name      # the judge's format example names one
    assert "payment_dispute" in prompts.signals_prompt("hi") and "billing" in prompts.signals_prompt("hi")


def test_a_risk_can_have_its_own_threshold():
    from kintsugi import risk_config
    cfg = risk_config.load()
    assert cfg.threshold_for("fraud_signs") > cfg.threshold_for("payment_dispute") == cfg.threshold
