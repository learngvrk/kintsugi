"""build_facts: one typed record per case; every derived fact is one line of code and one test."""
from datetime import date

import pytest

from kintsugi.facts import build_facts
from kintsugi.promises import CALLBACK, CREDIT, REPLACEMENT_IF_LATE, Promise
from kintsugi.transcripts import Reading

TODAY = date(2026, 12, 19)


def facts(order=None, signals=None, event=None, readings=(), promises=(), repeat=0, tier="Silver"):
    o = {"order_id": "O1", "amount": 34.0, "delivered": True, "days_late": 0, "fragile": False,
         "carrier_status": "delivered", **(order or {})}
    ctx = {"customer": {"tier": tier}, "order": {"id": "O1"}, "order_facts": o, "repeat_contacts": repeat,
           "readings": list(readings), "promises": list(promises)}
    s = {"root_causes": ["none"], "wants": ["acknowledgement"], "sentiment": "negative", "churn_risk": "low",
         "urgency": "low", **(signals or {})}
    return build_facts(event or {}, ctx, s, TODAY)


def test_basic_fields():
    f = facts(order={"days_late": 6}, signals={"root_causes": ["late_delivery"]}, repeat=2, tier="Gold")
    assert (f.tier, f.order_id, f.order_amount, f.days_late, f.causes, f.repeat_contacts) == \
           ("Gold", "O1", 34.0, 6, ("late_delivery",), 2)


def test_no_order():
    f = build_facts({}, {"customer": {"tier": "Bronze"}, "order": None, "order_facts": None}, {}, TODAY)
    assert f.order_id is None and f.order_amount is None and not f.needs_photo and not f.needs_return


@pytest.mark.parametrize("amount, photo, causes, expected", [
    (34.0, False, ["damaged_item"], True),
    (34.0, True, ["damaged_item"], False),
    (10.0, False, ["damaged_item"], False),         # at the threshold: no photo needed
    (34.0, False, ["defective_item"], False),       # defective is not damage
])
def test_needs_photo(amount, photo, causes, expected):
    f = facts(order={"amount": amount}, signals={"root_causes": causes}, event={"photo": photo})
    assert f.needs_photo is expected


@pytest.mark.parametrize("amount, fragile, expected", [(249.0, False, True), (249.0, True, False), (9.0, False, False)])
def test_needs_return(amount, fragile, expected):
    assert facts(order={"amount": amount, "fragile": fragile}).needs_return is expected


def test_damage_and_wants():
    f = facts(signals={"root_causes": ["defective_item"], "wants": ["refund"]})
    assert f.damaged_or_defective and not f.damaged and f.wants_refund


def test_promises_by_kind():
    ps = [Promise(CREDIT, "c", amount=10.0), Promise(CREDIT, "no amount"),
          Promise(CALLBACK, "late", due_on="2026-12-11"), Promise(CALLBACK, "not yet", due_on="2026-12-20"),
          Promise(REPLACEMENT_IF_LATE, "r", due_on="2026-12-18")]
    f = facts(promises=ps)
    assert [p.text for p in f.unpaid_credit_promises] == ["c"]
    assert [p.text for p in f.overdue_callbacks] == ["late"]
    assert [p.text for p in f.conditional_replacements] == ["r"]


def test_prior_frustration_comes_from_contacts_on_this_order():
    readings = [Reading("chat", "2026-12-14T10:00", "O1", peak="high", quote="this is ridiculous"),
                Reading("call", "2026-12-01T10:00", "O9", peak="mild", quote="late")]
    f = facts(readings=readings)
    assert f.high_prior_frustration and f.prior_frustration_quote == "this is ridiculous"
    assert f.prior_frustration_from == "chat, 2026-12-14"


def test_no_frustration_when_no_contact_showed_any():
    f = facts(readings=[Reading("chat", "2026-12-14T10:00", "O1")])
    assert f.prior_frustration == "none" and not f.high_prior_frustration and f.prior_frustration_quote is None


def test_as_dict_includes_derived_facts():
    d = facts(promises=[Promise(CREDIT, "c", amount=10.0)]).as_dict()
    assert d["needs_return"] is True and d["promises"][0]["promise"] == "c"
