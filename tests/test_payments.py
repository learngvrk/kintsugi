"""Billing records (payments table): the facts a duplicate-charge rule will read."""
from kintsugi import database as db


def test_every_order_has_one_charge_for_its_price():
    for o in db.q("SELECT * FROM orders"):
        charges = [p for p in db.get_payments(o["id"]) if p["kind"] == "charge"]
        assert charges and charges[0]["amount"] == o["amount"] and charges[0]["customer_id"] == o["customer_id"]


def test_priya_has_an_open_duplicate_charge_on_the_watch_band():
    dups = db.open_duplicate_charges("O1007")
    assert [d["id"] for d in dups] == ["PAY-O1007-2"] and dups[0]["amount"] == 39.0


def test_lenas_duplicate_was_already_refunded():
    assert len([p for p in db.get_payments("O1010") if p["kind"] == "charge"]) == 2
    assert db.open_duplicate_charges("O1010") == []


def test_diego_was_charged_once():
    assert db.open_duplicate_charges("O1006") == []
