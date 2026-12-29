"""The form that the live agent fills in to finish (agent_behind.plan_form): strict types, no model needed."""
import pytest

pytest.importorskip("pydantic")
from pydantic import ValidationError  # noqa: E402

from kintsugi import agent_behind as ab, customer_requests as cr, risk_config  # noqa: E402

ACTION = {"kind": "refund", "order_id": "O1007", "reason_code": "duplicate_charge", "reason": "second charge", "evidence": "charged twice"}
REQUEST = {"id": "Q1", "kind": "extra_charge", "order_id": "O1007", "reason_code": "duplicate_charge"}
PLAN = {"summary": "s", "requests": [REQUEST], "actions": [ACTION]}


def _errors(plan):
    with pytest.raises(ValidationError) as e:
        ab.plan_form().model_validate(plan)
    return {".".join(str(p) for p in x["loc"]) for x in e.value.errors()}


def test_a_good_plan_passes_and_an_empty_request_list_is_allowed():
    assert ab.plan_form().model_validate(PLAN).requests[0].kind == "extra_charge"
    assert ab.plan_form().model_validate({**PLAN, "requests": []}).requests == []


@pytest.mark.parametrize("change, where", [
    ({"requests": [{**REQUEST, "kind": "money_back"}]}, "requests.0.kind"),
    ({"requests": [{**REQUEST, "reason_code": "because"}]}, "requests.0.reason_code"),
    ({"actions": [{**ACTION, "kind": "pay"}]}, "actions.0.kind"),
    ({"actions": [{**ACTION, "reason_code": "because"}]}, "actions.0.reason_code"),
    ({"actions": [{**ACTION, "amount": 500}]}, "actions.0.amount"),       # code computes every amount
    ({"actions": [{k: v for k, v in ACTION.items() if k != "evidence"}]}, "actions.0.evidence"),
])
def test_a_wrong_value_is_refused(change, where):
    assert _errors({**PLAN, **change}) == {where}


def test_the_request_list_is_required():
    assert _errors({k: v for k, v in PLAN.items() if k != "requests"}) == {"requests"}


def test_the_lists_are_those_of_the_code():
    defs = ab.plan_form().model_json_schema()["$defs"]
    assert defs["Action"]["properties"]["kind"]["enum"] == list(ab.KINDS)
    assert defs["Request"]["properties"]["kind"]["enum"] == list(cr.KINDS)
    assert set(defs["Action"]["properties"]["reason_code"]["enum"]) == set(ab.REASONS) | set(risk_config.load().risks)
