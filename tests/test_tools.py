"""Tools on a temporary database: the money rules hold inside the tools, whoever calls them (code or LLM)."""
import pytest

from kintsugi import database as db, tools
from kintsugi.promises import CREDIT, REPLACEMENT_IF_LATE, Promise, from_row
from conftest import make_customer, make_event


def test_refund_within_tier_limit_runs_at_once():
    ev, cust = make_event("C002"), make_customer("C002")            # Silver: refund limit $75
    r = tools.issue_refund(ev["id"], cust, 60.0, "test", db.get_order("O1002"))
    assert r["status"] == "executed" and r["tier_limit"] == 75
    assert db.get_actions(event_id=ev["id"])[0]["decided_by"] == "agent"


def test_refund_above_tier_limit_waits_for_staff():
    ev, cust = make_event("C003", "O1003"), make_customer("C003")   # Bronze: refund limit $25
    r = tools.issue_refund(ev["id"], cust, 34.0, "test", db.get_order("O1003"))
    assert r["status"] == "pending_approval" and r["tier_limit"] == 25
    assert db.get_actions(event_id=ev["id"])[0]["decided_by"] is None


def test_replacement_records_the_return_label():
    ev, cust = make_event("C001", "O1001"), make_customer("C001")
    r = tools.send_replacement(ev["id"], cust, db.get_order("O1001"), "defective", return_label=True)
    assert r["return_label"] and "return label" in db.get_actions(event_id=ev["id"])[0]["detail"]


# ---------- apply_credit: promised credits, no stacking, goodwill cap ----------
def test_promised_credit_skips_the_goodwill_cap():
    ev, cust = make_event("C002"), make_customer("C002")
    r = tools.apply_credit(ev["id"], cust, 10.0, "promised on call", goodwill=None)
    assert r["status"] == "executed" and r["credit_type"] == "promised"


def test_goodwill_tops_up_a_promised_credit_to_the_tier_amount():
    ev, cust = make_event("C002"), make_customer("C002")            # Silver goodwill amount: $15
    tools.apply_credit(ev["id"], cust, 10.0, "promised", goodwill=None)
    r = tools.apply_credit(ev["id"], cust, 5.0, "top-up", goodwill={"scope": "profile"})
    assert r["status"] == "executed" and r["credit_type"] == "goodwill" and r["given_before"] == 0


def test_no_stacking_refuses_a_full_goodwill_on_top_of_a_promise():
    ev, cust = make_event("C002"), make_customer("C002")
    tools.apply_credit(ev["id"], cust, 10.0, "promised", goodwill=None)
    r = tools.apply_credit(ev["id"], cust, 15.0, "late delivery", goodwill={"scope": "profile"})
    assert r["status"] == "refused" and r["max_allowed"] == 5.0
    assert len(db.get_actions(event_id=ev["id"])) == 1             # nothing written


def test_goodwill_cap_per_profile():
    cust = make_customer("C002")
    first = tools.apply_credit(make_event("C002")["id"], cust, 15.0, "late", goodwill={"scope": "profile"})
    second = tools.apply_credit(make_event("C002")["id"], cust, 15.0, "late again", goodwill={"scope": "profile"})
    assert first["status"] == "executed"
    assert second["status"] == "capped" and second["given"] == 1 and second["cap"] == 1


@pytest.mark.parametrize("scope, expected", [("account", "capped"), ("profile", "executed")])
def test_cap_scope_decides_whether_another_profile_counts(scope, expected):
    """Marcus (C002) and Sara (C007) share account A-PEAK. Business-account policy: count per profile."""
    tools.apply_credit(make_event("C002")["id"], make_customer("C002"), 15.0, "late", goodwill={"scope": "profile"})
    r = tools.apply_credit(make_event("C007", "O1008")["id"], make_customer("C007"), 15.0, "late",
                           goodwill={"scope": scope})
    assert r["status"] == expected


def test_goodwill_must_be_given_explicitly():
    with pytest.raises(TypeError):
        tools.apply_credit(1, make_customer(), 5.0, "no goodwill argument")


# ---------- cases, escalation, callbacks, promises ----------
def test_route_team_by_wording():
    assert tools.route_team("Carrier trace for O1005") == "Logistics"
    assert tools.route_team("Refund query") == "Order to Cash"
    assert tools.route_team("Dented kettle") == "Quality"
    assert tools.route_team("Say thanks") == "Customer Care"


def test_create_case_writes_a_ticket_and_an_action():
    ev = make_event()
    tools.create_case(ev["id"], make_customer(), "Carrier trace for O1002", "stuck", team="Not a team")
    case = db.get_cases(ev["id"])[0]
    assert case["team"] == "Logistics" and case["source"] == "agent"     # unknown team -> routed by wording
    assert db.get_actions(event_id=ev["id"])[0]["kind"] == "case"


def test_escalation_opens_a_customer_care_ticket():
    ev = make_event()
    r = tools.escalate(ev["id"], make_customer(), "2 contacts", who="supervisor")
    case = db.get_cases(ev["id"])[0]
    assert r["who"] == "supervisor" and case["team"] == "Customer Care" and case["priority"] == "high"
    assert "within 24 hours" in case["summary"]


def test_callback_is_recorded_as_an_open_promise():
    ev = make_event()
    r = tools.schedule_callback(ev["id"], make_customer(), 24, "senior agent")
    assert r["when"] == "Sun 20 Dec, 10:00"                              # frozen now + 24h
    opened = [p for p in db.get_open_promises("C002") if p["promise"].startswith("Callback")]
    assert opened and opened[0]["due_on"] == "2026-12-20" and opened[0]["kind"] == "callback"


def test_record_promise_from_a_transcript():
    credit = Promise(CREDIT, "Apply $10 credit (call)", amount=10.0)
    tools.record_promise("C002", credit, kept=True)
    tools.record_promise("C002", Promise(REPLACEMENT_IF_LATE, "Express replacement", due_on="2026-12-20"), kept=False)
    rows = {p["promise"]: (p["kept"], p["kind"]) for p in db.q("SELECT * FROM promises WHERE customer_id='C002'")}
    assert rows["Apply $10 credit (call)"] == (1, "credit")
    assert rows["Express replacement"] == (0, "replacement_if_not_delivered")
    assert credit.id is not None                       # now a record: a second call only marks it kept


def test_record_promise_marks_an_open_row_kept():
    open_row = from_row(db.get_open_promises("C004")[0])
    tools.record_promise("C004", open_row, kept=True)
    assert db.get_open_promises("C004") == []


# ---------- staff decisions (human in the loop) ----------
def _pending_refund():
    ev = make_event("C003", "O1003")
    r = tools.issue_refund(ev["id"], make_customer("C003"), 34.0, "mugs", db.get_order("O1003"))
    return ev, r["action_id"]


def test_approving_a_held_refund_posts_it_and_emails_the_customer():
    ev, aid = _pending_refund()
    tools.decide(aid, approve=True, staff="Ana")
    a = db.get_actions(event_id=ev["id"])[0]
    assert a["status"] == "executed" and a["decided_by"] == "Ana"
    assert [c["title"] for c in db.get_cases(ev["id"])] == ["Post refund $34"]
    mail = db.get_outbox(ev["id"])[0]
    assert mail["kind"] == "follow_up" and "$34" in mail["body"]


def test_rejecting_a_held_refund_still_tells_the_customer():
    ev, aid = _pending_refund()
    tools.decide(aid, approve=False)
    assert db.get_actions(event_id=ev["id"])[0]["status"] == "rejected"
    assert db.get_cases(ev["id"]) == []
    assert "senior teammate" in db.get_outbox(ev["id"])[0]["body"]


# ---------- routing tickets ----------
def test_fulfilment_requests_are_kept_apart_from_tickets():
    ev = make_event("C001", "O1001")
    tools.send_replacement(ev["id"], make_customer("C001"), db.get_order("O1001"), "defective", return_label=True)
    tools.fulfilment_tickets(ev["id"], db.get_order("O1001"), ["defective_item"], history=[])
    by_source = {}
    for c in db.get_cases(ev["id"]):
        by_source.setdefault(c["source"], []).append(c["title"])
    assert by_source["fulfilment"] == ["Ship express replacement", "Email a prepaid return label"]
    assert by_source["routing"] == ["Check batch and packaging: O1001"]


def test_no_carrier_claim_for_an_order_still_in_transit():
    ev = make_event("C005", "O1005")
    tools.apply_credit(ev["id"], make_customer("C005"), 15.0, "late", goodwill={"scope": "profile"})
    history = [{"order_id": "O1005", "transcript": "the carrier lost it", "channel": "email",
                "created_at": "2026-12-15T10:00"}]
    tools.fulfilment_tickets(ev["id"], db.get_order("O1005"), ["late_delivery"], history,
                             facts={"delivered": False, "days_late": 17})
    assert not any("carrier claim" in c["title"] for c in db.get_cases(ev["id"]))


def test_transcript_promise_to_a_team_becomes_a_ticket():
    ev = make_event("C005", "O1005")
    history = [{"order_id": "O1005", "channel": "email", "created_at": "2026-12-15T10:00",
                "transcript": "Agent: I'll pass this to our logistics team today."}]
    tools.fulfilment_tickets(ev["id"], db.get_order("O1005"), ["delayed_shipment"], history)
    t = db.get_cases(ev["id"])[0]
    assert t["team"] == "Logistics" and t["title"] == "Do what was promised: O1005"
    assert "I'll pass this to our logistics team today." in t["summary"]


@pytest.mark.parametrize("days, late", [(None, False), (0, False), (30, False), (31, True), (75, True)])
def test_the_refund_window_is_in_the_tool(days, late):
    from datetime import timedelta
    from kintsugi import clock
    order = {**db.get_order("O1003"), "delivered_on": days if days is None else
             (clock.today() - timedelta(days=days)).isoformat()}
    assert bool(tools.after_window(order)) is late


def test_a_duplicate_charge_has_no_window():
    ev, cust = make_event("C001", "O1007"), make_customer("C001")      # delivered 63 days ago
    assert tools.refund_duplicate_charge(ev["id"], cust, db.open_duplicate_charges("O1007")[0])["status"] == "executed"
    r = tools.send_replacement(ev["id"], cust, db.get_order("O1007"), "t")
    assert r["status"] == "pending_approval" and "delivered 63 days ago" in r["after_window"]
