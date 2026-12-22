"""The pure helpers around the decision table: mapping LLM labels onto the fixed lists, the order record
overriding the label, lane rules. (The table rows themselves get row-by-row tests in refactor step 3.)"""
import pytest

from kintsugi import workflow
from kintsugi.workflow import Plan


@pytest.mark.parametrize("raw, expected", [
    (["late_delivery"], ["late_delivery"]),
    (["Late-Delivery"], ["late_delivery"]),
    (["shipping delay"], ["late_delivery"]),
    (["parcel still not arrived"], ["delayed_shipment"]),      # checked before plain "late"
    (["in transit"], ["delayed_shipment"]),
    (["broken mug"], ["damaged_item"]),
    (["stopped working"], ["defective_item"]),
    (["agent promised a callback"], ["broken_promise"]),
    (["praise"], ["none"]),
    (["rude driver"], ["other"]),
    ([], ["none"]),
    (None, ["none"]),
    (["late delivery", "Late_Delivery"], ["late_delivery"]),   # duplicates collapse
])
def test_normalize_causes(raw, expected):
    assert workflow.normalize_causes(raw) == expected


@pytest.mark.parametrize("raw, expected", [
    (["full_refund"], ["refund"]),
    (["money back"], ["refund"]),
    (["new one"], ["replacement"]),
    (["voucher"], ["credit"]),
    (["where is my parcel"], ["status_update"]),
    (["no action"], ["nothing"]),
    (["an apology"], ["acknowledgement"]),
    (None, ["acknowledgement"]),
])
def test_normalize_wants(raw, expected):
    assert workflow.normalize_wants(raw) == expected


def test_order_record_beats_label_when_not_delivered():
    causes, why = workflow.reconcile_with_order(["late_delivery"], {"delivered": False, "delivered_on": None})
    assert causes == ["delayed_shipment"] and "late_delivery -> delayed_shipment" in why


def test_order_record_beats_label_when_delivered():
    causes, why = workflow.reconcile_with_order(["delayed_shipment", "damaged_item"],
                                                {"delivered": True, "delivered_on": "2026-12-10"})
    assert causes == ["damaged_item", "late_delivery"] and "2026-12-10" in why


def test_label_kept_when_it_agrees_or_no_order():
    assert workflow.reconcile_with_order(["late_delivery"], {"delivered": True, "delivered_on": "x"}) == (["late_delivery"], None)
    assert workflow.reconcile_with_order(["late_delivery"], None) == (["late_delivery"], None)


def test_goodwill_scope_comes_from_policy_yaml_not_retrieval():
    from kintsugi.policy import POLICY
    assert workflow.goodwill_scope({"business_account": True}) == POLICY.business_account_scope == "profile"
    assert workflow.goodwill_scope({"business_account": False}) == "account"
    assert workflow.goodwill_scope({}) == "account"


@pytest.mark.parametrize("text, expected", [("Apply $10 credit", 10.0), ("$12.50 back", 12.5), ("no amount", 10.0)])
def test_amount(text, expected):
    assert workflow._amount(text) == expected


def _plan(actions=(), human=(), **notes):
    p = Plan()
    p.actions, p.human_reasons, p.notes = list(actions), list(human), notes
    return p


@pytest.mark.parametrize("plan, held, expected", [
    (_plan(), True, "needs_human"),
    (_plan(human=["goodwill cap reached"]), False, "needs_human"),
    (_plan([{"kind": "refund", "status": "pending_approval"}]), False, "needs_human"),
    (_plan(need_photo="replacement"), False, "waiting_on_customer"),
    (_plan([{"kind": "callback", "status": "executed"}]), False, "actions_created"),
    (_plan([{"kind": "case", "status": "executed"}]), False, "actions_created"),
    (_plan([{"kind": "credit", "status": "executed"}]), False, "auto_resolved"),
    (_plan(), False, "auto_resolved"),
])
def test_lane(plan, held, expected):
    assert workflow.lane(plan, held) == expected


def test_may_do_case_may_not_repeat_a_done_action():
    done = [{"kind": "credit", "amount": 10.0, "status": "executed"}]
    assert workflow.repeats_done_action("Missing $10 credit", done) == "credit $10"
    assert workflow.repeats_done_action("Check the depot", done) is None
    assert workflow.repeats_done_action("Missing credit", [{"kind": "credit", "amount": 10, "status": "rejected"}]) is None


def test_plan_records_each_row_once_and_ignores_none():
    p = Plan()
    p.match("D2"); p.match("D2"); p.match("D3")
    assert p.rows == ["D2", "D3"]
    assert p.add(None) is None and p.actions == []
