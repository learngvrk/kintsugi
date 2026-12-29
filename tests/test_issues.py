"""The issue list (docs/design/issues.md): each problem and each request belongs to one order.

The cases are in live_tests/issue_cases.yaml. Here the reading of the LLM is typed in from `expect_issues`, so these
tests show what the CODE does with a perfect reading. How well the LLM reads is a live score (evals.message_scores).

GAPS are the cases that the code does not handle yet: the rules run once, on the order of the message. They are strict
xfails: when a build step fixes one, the test fails until the case is taken off the list."""
import pytest

import evals
from kintsugi import agent, agent_behind as ab, database as db, own_cases, signals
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
    asked = [{**r, "order_id": i["order_id"]} for i in issues for r in i["requests"]]
    causes = list(dict.fromkeys(c for i in issues for c in i["causes"] if c != "none"))
    wants = [r["kind"] for r in asked if r["kind"] in ("refund", "replacement", "credit") and not r.get("withdrawn")]
    return {"root_causes": causes or ["none"], "wants": wants or ["nothing"], "requests": asked, "issues": issues,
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
    listed = evals.reading_score(CASES["IS-01"], _result([VASE], issues=[{"order_id": "O4002", "causes": ["damaged_item"]}]))
    assert (flat["causes_right"], listed["causes_right"], listed["causes"]) == (0, 1, 1)


@pytest.mark.parametrize("requests, right", [
    ([], 1), ([{"kind": "refund", "order_id": "O4009", "state": "withdrawn"}], 1),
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
