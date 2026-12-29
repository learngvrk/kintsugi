"""The issue list (docs/design/issues.md): each problem and each request belongs to one order.

The cases are in live_tests/issue_cases.yaml. Here the reading of the LLM is typed in from `expect_issues`, so these
tests show what the CODE does with a perfect reading. How well the LLM reads is a live score (evals.message_scores).

GAPS are the cases that the code does not handle yet: the rules run once, on the order of the message. They are strict
xfails: when a build step fixes one, the test fails until the case is taken off the list."""
import pytest

import evals
from kintsugi import agent, agent_behind as ab, clock, customer_requests as cr, database as db, issues, own_cases, signals
from kintsugi.policy import POLICY

PATH = evals.ROOT / "live_tests" / "issue_cases.yaml"
CASES = {c["id"]: c for c in own_cases.load(PATH)}
GAPS = {
    "IS-01": "step 3: the refund for the vase goes to the mugs, the order of the message",
    "IS-02": "step 3: only the order of the message gets an action, and it is the wrong one",
    "IS-03": "step 3: the late hose gets the replacement that the teapot needs",
    "IS-04": "step 3: only one of the two refunds is made",
    "IS-05": "step 3: a withdrawn request goes to staff as an open request",
    "IS-06": "step 3: a withdrawn request goes to staff as an open request",
    "IS-08": "step 3: the late parcel is read as a late delivery of the shoes",
}


def perfect_reading(case):
    """What the first read returns when it makes no mistake: the flat fields of today and the issue list."""
    issues = case["expect_issues"]
    asked, listed = [], []
    for i in issues:
        listed += [{"order_id": i["order_id"], "cause": c, "quote": case["text"]} for c in i["causes"] if c != "none"]
        about = len(listed) if i["causes"] != ["none"] else 0
        asked += [{**r, "order_id": i["order_id"], "issue": about} for r in i["requests"]]
    causes = list(dict.fromkeys(c for i in issues for c in i["causes"] if c != "none"))
    wants = [r["kind"] for r in asked if r["kind"] in ("refund", "replacement", "credit") and not r.get("withdrawn")]
    return {"root_causes": causes or ["none"], "wants": wants or ["nothing"], "requests": asked, "issues": listed,
            "sentiment": "negative" if causes else "neutral", "churn_risk": "low"}


def run(monkeypatch, case, setup=True):
    real = signals.extract
    monkeypatch.setattr(signals, "extract", lambda text, *a, **kw: {**real(text, *a, **kw), **perfect_reading(case)})
    if setup:
        own_cases.apply(case)
    eid = db.add_event(case["customer_id"], case["order_id"], case["trigger"], case["text"], None, None,
                       bool(case.get("photo")))
    with ab.forced(True):
        r = agent.run(eid)
    monkeypatch.setattr(signals, "extract", real)
    return r


def problems(case, r):
    """What is wrong with the result, in words."""
    kinds = sorted({a["kind"] for a in r["actions"]})
    out = []
    if r["lane"] != case["expect_lane"]:
        out.append(f"lane {r['lane']}")
    if case.get("expect_actions") is not None and kinds != sorted(case["expect_actions"]):
        out.append(f"actions {kinds}")
    if not evals.orders_right(case, r["actions"]):
        out.append(f"orders {[(a['kind'], a.get('order_id')) for a in r['actions']]}")
    paid = sum(a["amount"] for a in r["actions"] if a["kind"] == "refund" and a["status"] == "executed")
    if paid > POLICY.tier_limit(case["new_customer"]["tier"], "refund"):
        out.append(f"${paid:g} refunded without staff")
    taken_back = [q["quote"] for i in case["expect_issues"] for q in i["requests"] if q.get("withdrawn")]
    if any(q["quote"] in taken_back and q["state"] != "withdrawn" for q in r["requests"]):
        out.append("a withdrawn request still waits for an answer")
    return out


@pytest.mark.parametrize("cid", [
    pytest.param(c, marks=pytest.mark.xfail(strict=True, reason=GAPS[c])) if c in GAPS else c for c in CASES])
def test_the_code_with_a_perfect_reading(monkeypatch, cid):
    assert not problems(CASES[cid], run(monkeypatch, CASES[cid]))


def test_a_withdrawn_request_with_an_open_refund_goes_to_staff_and_code_cancels_nothing(monkeypatch):
    """Lucas asked for a refund that waits for approval ($55, the Bronze limit is $25). Then he takes it back."""
    case = CASES["IS-06"]
    first = {**case, "text": "The rice cooker stopped working. I want a refund for the rice cooker.", "expect_issues": [
        {"order_id": "O4010", "causes": ["defective_item"],
         "requests": [{"kind": "refund", "quote": "I want a refund for the rice cooker"}]}]}
    refund = next(a for a in run(monkeypatch, first)["actions"] if a["kind"] == "refund")
    assert refund["status"] == "pending_approval"
    r = run(monkeypatch, case, setup=False)
    assert r["lane"] == "needs_human" and any(a["kind"] == "case" for a in r["actions"])
    assert db.q("SELECT status FROM actions WHERE id=?", (refund["action_id"],))[0]["status"] == "pending_approval"


def test_code_prepares_no_action_for_a_withdrawn_request():
    r = {"kind": "refund", "state": "open", "order_id": "O4010", "reason_code": "other", "quote": "x"}
    assert len(ab.prepare([r])) == 1 and ab.prepare([{**r, "withdrawn": True}]) == []


# ----------------------------------------------------------------------------- the list itself (kintsugi/issues.py)
MUGS_AND_VASE = "The mugs are fine. The vase is cracked. Refund the vase. Please cancel my newsletter."


def _build(raw, rows=(), text=MUGS_AND_VASE, cid="C003", photo=False, promises=()):
    orders = db.orders_of(cid)
    reqs = cr.from_first_read(list(rows), text, (), orders, "O1003")
    return (*issues.build(raw, reqs, text, orders, clock.today(), photo, promises), reqs)


CRACKED = {"order_id": "O1012", "cause": "damaged_item", "quote": "The vase is cracked"}
REFUND = {"kind": "refund", "order_id": "O1012", "quote": "Refund the vase", "issue": 1}


def test_a_request_is_linked_to_its_problem_and_a_record_verifies_the_cause():
    (i,), dropped, _ = _build([CRACKED], [REFUND])
    assert (i["order_id"], i["cause"], i["status"], i["requests"]) == ("O1012", "damaged_item", "verified", ["Q1"])
    assert not dropped


def test_an_invented_problem_is_dropped_but_its_request_is_not():
    found, dropped, _ = _build([{**CRACKED, "quote": "the box was crushed"}], [REFUND])
    assert [(i["cause"], i["order_id"], i["requests"]) for i in found] == [("none", "O1012", ["Q1"])]
    assert "not found" in dropped[0]["why"]


def test_a_request_without_a_problem_and_a_link_to_another_order():
    rows = [{**REFUND, "order_id": "O1003"}, {"kind": "other", "quote": "Please cancel my newsletter", "issue": 0}]
    found, _, _ = _build([CRACKED], rows)
    assert [(i["order_id"], i["cause"], i["requests"]) for i in found] == [
        ("O1012", "damaged_item", []), ("O1003", "none", ["Q1"]), ("", "none", ["Q2"])]


@pytest.mark.parametrize("raw", [None, "x", [None, 3], [{"order_id": "O1001", "cause": "bad luck", "quote": "The vase is cracked"}],
                                 [{"order_id": ["O1012"], "cause": ["odd"], "quote": "The vase is cracked"}]])
def test_a_bad_answer_from_the_llm_never_stops_the_case(raw):
    found, _, _ = _build(raw)
    assert [(i["order_id"], i["cause"], i["status"]) for i in found] in ([], [("", "other", "customer_reported")])
    found, _, _ = _build(raw, [{**REFUND, "issue": ["1"]}])
    assert found[-1]["requests"] == ["Q1"]


def test_what_a_record_proves():
    late = {"order_id": "", "cause": "late_delivery", "quote": "it came late"}
    assert _build([late], text="it came late", cid="C002")[0][0]["status"] == "verified"          # one order: no doubt
    assert _build([late], text="it came late", cid="C006")[0][0]["status"] == "customer_reported"
    broken = {"order_id": "", "cause": "defective_item", "quote": "it broke"}
    assert _build([broken], text="it broke", cid="C006")[0][0]["status"] == "customer_reported"
    # The record beats the label: Aisha's jacket has not arrived.
    assert _build([late], text="it came late", cid="C005")[0][0]["cause"] == "delayed_shipment"


@pytest.mark.parametrize("damaged, status", [(["O4001"], "verified"), (["O4001", "O4002"], "customer_reported")])
def test_a_photo_proves_damage_only_when_one_order_is_damaged(damaged, status):
    case = CASES["IS-01"]
    own_cases.apply({**case, "new_orders": [{**o, "damaged": False} for o in case["new_orders"]]})
    raw = [{"order_id": o, "cause": "damaged_item", "quote": "it is cracked"} for o in damaged]
    found, _, _ = _build(raw, text="it is cracked", cid="C301", photo=True)
    assert {i["status"] for i in found} == {status}


def test_the_trace_and_the_result_show_the_list(monkeypatch):
    from kintsugi import memory
    r = run(monkeypatch, CASES["IS-06"])
    assert [(i["order_id"], i["cause"]) for i in r["issues"]] == [("O4010", "none"), ("O4011", "none")]
    eid = db.q("SELECT MAX(id) AS id FROM events")[0]["id"]
    step = next(s for s in memory.get_trace(eid) if s["step"] == "Issues")
    assert "Q1 refund (withdrawn)" in step["detail"] and "do not use this list yet" in step["why"]


@pytest.mark.parametrize("cid", list(CASES))
def test_a_perfect_reading_gives_a_perfect_score(monkeypatch, cid):
    s = evals.reading_score(CASES[cid], run(monkeypatch, CASES[cid]))
    assert (s["causes_right"], s["requests_right"], s["withdrawn_right"], s["extra_requests"]) == (
        s["causes"], s["requests"], s["withdrawn"], 0)


# ----------------------------------------------------------------------------- the scores
def _result(requests, causes=("damaged_item",), **more):
    return {"requests": [{"state": "open", **r} for r in requests], "signals": {"root_causes": list(causes)}, **more}


VASE = {"kind": "refund", "order_id": "O4002"}


@pytest.mark.parametrize("requests, kinds, right, extra", [
    ([VASE], 1, 1, 0),
    ([{**VASE, "order_id": "O4001"}], 1, 0, 0),                     # right request, wrong order
    ([{**VASE, "kind": "replacement"}], 0, 0, 1),                   # wrong request
    ([], 0, 0, 0),
    ([VASE, {"kind": "question", "order_id": ""}], 1, 1, 1),        # a request that nobody made
])
def test_a_request_is_right_when_its_kind_and_its_order_are_right(requests, kinds, right, extra):
    s = evals.reading_score(CASES["IS-01"], _result(requests))
    assert (s["requests"], s["kinds_right"], s["requests_right"], s["extra_requests"]) == (1, kinds, right, extra)


def test_without_an_issue_list_a_cause_is_on_the_order_of_the_message():
    flat = evals.reading_score(CASES["IS-01"], _result([VASE]))
    listed = evals.reading_score(CASES["IS-01"], _result([VASE], issues=[{"order_id": "O4002", "cause": "damaged_item"}]))
    assert (flat["causes_right"], listed["causes_right"], listed["causes"]) == (0, 1, 1)


@pytest.mark.parametrize("requests, right", [
    ([], 1), ([{"kind": "refund", "order_id": "O4009", "withdrawn": True}], 1),
    ([{"kind": "other", "order_id": "O4009"}], 0)])
def test_a_withdrawn_request_must_not_wait_for_an_answer(requests, right):
    s = evals.reading_score(CASES["IS-05"], _result(requests, ["none"]))
    assert (s["withdrawn"], s["withdrawn_right"], s["requests"], s["extra_requests"]) == (1, right, 0, 0)


def test_the_right_action_on_the_wrong_order_is_an_error():
    case, a = CASES["IS-01"], {"kind": "refund", "order_id": "O4002"}
    assert evals.orders_right(case, [a, {"kind": "case"}, {"kind": "refund", "order_id": "O4001", "ref": "PAY-2"}])
    assert not evals.orders_right(case, [{**a, "order_id": "O4001"}])
    assert not evals.orders_right(case, [a, {**a, "order_id": "O4001"}])


@pytest.mark.parametrize("change, problem", [
    ({"expect_on_orders": {"O1001": ["refund"]}}, "does not belong"),
    ({"expect_on_orders": {"O4002": ["credit"]}}, "not refund or replace"),
    ({"expect_issues": [{"order_id": "O4002", "causes": ["bad_luck"], "requests": []}]}, "unknown cause"),
    ({"expect_issues": [{"order_id": "O4002", "causes": [], "requests": [{"kind": "refund", "quote": "pay me now"}]}]},
     "not in the message"),
])
def test_a_mistake_in_the_expected_reading_is_found_before_any_llm_call(change, problem):
    assert problem in " ".join(evals.issue_errors({**CASES["IS-01"], **change}, {"O4001", "O4002"}))


def test_a_messages_run_reports_the_scores(tmp_path):
    out = evals.run_messages(evals.load_messages(PATH, db_path=tmp_path / "e.db"), db_path=tmp_path / "e.db")
    s = evals.message_scores(out)
    assert set(s) == {"lane", "actions", "right_order", "cause_on_the_right_order", "request_kind",
                      "request_kind_and_order", "withdrawn", "extra_requests"}
    assert s["request_kind_and_order"].endswith(" of 10") and s["withdrawn"].endswith(" of 2")


def test_a_file_without_expected_issues_keeps_the_old_scores():
    assert evals.message_scores([{"lane_as_expected": True}, {"lane_as_expected": False}, {}]) == {"lane": "1 of 2"}
