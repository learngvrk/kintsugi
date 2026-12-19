from datetime import date

from kintsugi.tools import get_order_details
from conftest import make_order

TODAY = date(2026, 12, 19)


def test_no_order_gives_no_facts():
    assert get_order_details(None, TODAY) is None


def test_delivered_late():
    f = get_order_details(make_order(promised_on="2026-12-05", delivered_on="2026-12-11"), TODAY)
    assert f["delivered"] and f["days_late"] == 6 and f["delivered_on"] == "2026-12-11"


def test_delivered_early_counts_as_zero_days_late():
    f = get_order_details(make_order(promised_on="2026-12-05", delivered_on="2026-12-03"), TODAY)
    assert f["days_late"] == 0


def test_in_transit_counts_days_until_today():
    f = get_order_details(make_order(promised_on="2026-12-02", delivered_on=None, carrier_status="held at depot"), TODAY)
    assert not f["delivered"] and f["days_late"] == 17 and f["carrier_status"] == "held at depot"


def test_unknown_promised_date_means_lateness_unknown():
    f = get_order_details(make_order(promised_on=None), TODAY)
    assert f["days_late"] is None


def test_fragile_items_are_detected_from_the_item_name():
    assert get_order_details(make_order(item="Ceramic mug set"), TODAY)["fragile"]
    assert not get_order_details(make_order(item="Winter jacket"), TODAY)["fragile"]
