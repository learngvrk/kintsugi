"""The decision table as data: the condition language, the table's own checks, which rows match which facts,
and the handler branches the golden set doesn't reach."""
import pytest
import yaml

from kintsugi import database as db, memory, rules, workflow
from kintsugi.facts import build_facts
from kintsugi.handlers import Run
from kintsugi.promises import CALLBACK, CREDIT, REPLACEMENT_IF_LATE, Promise
from conftest import FIXED_NOW, make_event

TABLE = rules.load()


# ---------------------------------------------------------------- the condition language

@pytest.mark.parametrize("value, expected, ok", [
    (True, True, True), (1, True, True), (None, False, True), ("refund", False, False),
    (None, None, True), (0, None, False),
    ("Gold", "Gold", True), ("Silver", "Gold", False),
    (6, {"gt": 3}, True), (3, {"gt": 3}, False), (None, {"gt": 3}, False),
    (2, {"gte": 2}, True), (7, {"lte": 7}, True), (None, {"lte": 7}, False), (1, {"lt": 2}, True),
    (None, {"ne": True}, True), (False, {"ne": True}, True), (True, {"ne": True}, False),
    (False, {"is": False}, True), (None, {"is": False}, False),
    (("late_delivery", "other"), {"has": "late_delivery"}, True), (None, {"has": "x"}, False),
    (34.0, {"gt": "PHOTO_REQUIRED_ABOVE"}, True), (10.0, {"gt": "PHOTO_REQUIRED_ABOVE"}, False),
])
def test_check(value, expected, ok):
    assert rules.check(value, expected) is ok


def test_holds_needs_every_key():
    view = {"a": 1, "b": "x"}
    assert rules.holds({"a": True, "b": "x"}, view) and not rules.holds({"a": True, "b": "y"}, view)
    assert rules.holds(None, view) and rules.holds({}, view)


def test_unless_and_any():
    row = {"when": {"a": True}, "unless": {"b": True}}
    assert rules.row_matches(row, {"a": 1, "b": 0}) and not rules.row_matches(row, {"a": 1, "b": 1})
    row = {"any": [{"reason": "r1", "key": "k1", "when": {"a": True}}, {"reason": "r2", "when": {"b": True}}]}
    assert rules.matched_reasons(row, {"a": 1, "b": 0}) == [{"key": "k1", "reason": "r1"}]
    assert not rules.row_matches(row, {"a": 0, "b": 0})


# ---------------------------------------------------------------- the table checks itself at load

def test_table_loads_with_a_version_hash():
    assert TABLE["version"] >= 1 and len(TABLE["sha"]) == 8
    assert [r["id"].split("-")[0] for r in TABLE["rows"]][0] == "D2"


def _broken(**change):
    t = yaml.safe_load(rules.TABLE_PATH.read_text())
    t["rows"][0].update(change)
    return t


@pytest.mark.parametrize("change, message", [
    ({"do": "pay_twice"}, "unknown handler"),
    ({"when": {"dammaged": True}}, "unknown fact"),
    ({"when": {"plan.photo": True}}, "unknown plan fact"),
    ({"when": {"days_late": {"more_than": 3}}}, "bad operator"),
    ({"then": "x"}, "unknown key"),
    ({"id": "D12"}, "duplicate"),
    ({"scope": "message"}, "scope must be"),
    ({"scope": "order"}, "must be one block"),
])
def test_validate_rejects_typos(change, message):
    with pytest.raises(rules.TableError, match=message):
        rules.validate(_broken(**change))


def test_describe_in_words():
    assert rules.describe({"days_late": {"gt": "LATE_GOODWILL_AFTER_DAYS"}, "photo_attached": False,
                           "causes": {"has": "damaged_item"}, "delivered": {"is": False}}) == \
        "days_late > 3 (LATE_GOODWILL_AFTER_DAYS) and photo_attached: no and causes has damaged_item " \
        "and delivered is exactly false"


def test_thresholds_live_in_the_table():
    from kintsugi.policy import POLICY
    assert TABLE["thresholds"]["PHOTO_REQUIRED_ABOVE"] == 10 and TABLE["thresholds"]["RETURN_REQUIRED_ABOVE"] == 10
    assert POLICY.thresholds == TABLE["thresholds"]       # the policy text is filled from the same block


def test_a_new_threshold_needs_only_the_table():
    """A threshold added to the YAML works in rows and in the console without touching config.py."""
    t = _broken(when={"order_amount": {"gt": "REFUND_ABOVE"}})
    t["thresholds"]["REFUND_ABOVE"] = 50
    rules.validate(t)
    row = t["rows"][0]
    assert rules.holds(row["when"], {"order_amount": 60.0}, t["thresholds"])
    assert not rules.holds(row["when"], {"order_amount": 40.0}, t["thresholds"])
    assert rules.describe(row["when"], t["thresholds"]) == "order_amount > 50 (REFUND_ABOVE)"


def test_rows_compare_against_the_given_table_thresholds():
    assert rules.check(8.0, {"gt": "PHOTO_REQUIRED_ABOVE"}, {"PHOTO_REQUIRED_ABOVE": 5})
    assert not rules.check(8.0, {"gt": "PHOTO_REQUIRED_ABOVE"})       # the table's own 10


@pytest.mark.parametrize("value, message", [
    ("ten", "must be a number"), (True, "must be a number"), (None, "must be a number"),
])
def test_validate_rejects_a_threshold_that_is_not_a_number(value, message):
    t = _broken()
    t["thresholds"]["PHOTO_REQUIRED_ABOVE"] = value
    with pytest.raises(rules.TableError, match=message):
        rules.validate(t)


def test_validate_rejects_fractional_days():
    t = _broken()
    t["thresholds"]["LATE_GOODWILL_AFTER_DAYS"] = 3.5
    with pytest.raises(rules.TableError, match="whole days"):
        rules.validate(t)


def _row(rid):
    t = yaml.safe_load(rules.TABLE_PATH.read_text())
    return t, next(r for r in t["rows"] if r["id"] == rid)


def test_validate_rejects_an_unknown_for_each():
    t = _broken(for_each="unpaid_credit_promise")
    with pytest.raises(rules.TableError, match="unknown for_each"):
        rules.validate(t)


def test_validate_needs_the_with_settings_a_handler_reads():
    t, row = _row("D8-replace")
    del row["with"]
    with pytest.raises(rules.TableError, match="needs with"):
        rules.validate(t)


@pytest.mark.parametrize("entry, message", [
    ({"when": {"churn_risk": "high"}}, "needs a reason"),
    ({"reason": "high churn"}, "needs a reason and a when"),
    ({"reason": "{repeat_contact} contacts", "when": {"churn_risk": "high"}}, "unknown fact"),
    ({"reason": "{} contacts", "when": {"churn_risk": "high"}}, "unknown fact"),
    ({"reason": "{repeat_contacts contacts", "when": {"churn_risk": "high"}}, "bad reason text"),
])
def test_validate_checks_any_entries(entry, message):
    t, row = _row("D6")
    row["any"].append(entry)
    with pytest.raises(rules.TableError, match=message):
        rules.validate(t)


@pytest.mark.parametrize("key", ["name", "says"])
def test_validate_needs_name_and_says(key):
    t = _broken()
    del t["rows"][0][key]
    with pytest.raises(rules.TableError, match=f"missing {key}"):
        rules.validate(t)


def test_load_reads_the_file_once_per_process(tmp_path):
    """No hot reload: the table the rows use and the policy text the LLM reads (rendered once at start) can't drift
    apart after an edit. Restart the app to pick up a change; the trace records the table's sha."""
    path = tmp_path / "table.yaml"
    text = rules.TABLE_PATH.read_text()
    path.write_text(text)
    first = rules.load(path)
    path.write_text(text.replace("CARRIER_TRACE_AFTER_DAYS: 7", "CARRIER_TRACE_AFTER_DAYS: 5"))
    assert rules.load(path) is first
    assert first["thresholds"]["CARRIER_TRACE_AFTER_DAYS"] == 7


def test_validate_rejects_an_unlisted_threshold():
    t = _broken(when={"order_amount": {"gt": "REFUND_ABOVE"}})
    with pytest.raises(rules.TableError, match="REFUND_ABOVE is used but not listed"):
        rules.validate(t)


def test_every_row_says_what_it_does():
    assert all(r.get("name") and r.get("says") for r in TABLE["rows"])


# ---------------------------------------------------------------- which rows match (no tools, no database)

def run_for(causes=("none",), wants=("acknowledgement",), sentiment="negative", order=True, promises=(),
            churn="low", repeat=1, photo=False, tier="Silver", notes=None, actions=(), deadline=None, **order_facts):
    of = {"order_id": "O1", "amount": 34.0, "delivered": True, "delivered_on": "2026-12-12", "days_late": 0,
          "fragile": False, "carrier_status": "delivered", **order_facts}
    ctx = {"customer": {"id": "C1", "name": "Test", "tier": tier}, "order": {"id": "O1", "amount": of["amount"],
           "item": "Kettle"} if order else None, "order_facts": of if order else None, "repeat_contacts": repeat,
           "promises": list(promises)}
    s = {"root_causes": list(causes), "wants": list(wants), "sentiment": sentiment, "churn_risk": churn,
         "urgency": "low", "deadline": deadline}
    ev = {"id": 1, "photo": photo, "text": "t"}
    r = Run(ev, ctx, s, [], None, [], build_facts(ev, ctx, s, FIXED_NOW.date()))
    r.plan.notes.update(notes or {})
    r.plan.actions.extend(actions)
    return r


def matching(run):
    return [row["id"] for row in TABLE["rows"] if rules.row_matches(row, run.view)]


@pytest.mark.parametrize("kw, expected", [
    # D12 vs D8: a damage claim above $10 without a photo waits; with a photo it is replaced (or refunded)
    (dict(causes=["damaged_item"]), ["D12", "D8-replace-return"]),    # D8 is blocked later by plan.need_photo
    (dict(causes=["damaged_item"], photo=True), ["D8-replace-return"]),
    (dict(causes=["damaged_item"], photo=True, wants=["refund"]), ["D8-refund"]),
    (dict(causes=["defective_item"]), ["D8-replace-return"]),          # defective needs no photo
    (dict(causes=["damaged_item"], amount=8.0), ["D8-replace"]),       # at most $10: no photo, no return
    (dict(causes=["damaged_item"], amount=10.0), ["D8-replace"]),      # the threshold itself: still neither
    (dict(causes=["defective_item"], fragile=True), ["D8-replace"]),   # fragile: no return label
    (dict(causes=["defective_item"], amount=249.0), ["D8-replace-return"]),
    # D3: late delivery needs the record to show delivery more than 3 days late
    (dict(causes=["late_delivery"], days_late=6), ["D3"]),
    (dict(causes=["late_delivery"], days_late=3), ["D3-not-late-enough"]),
    (dict(causes=["late_delivery"], days_late=None), ["D3-not-late-enough"]),
    (dict(causes=["late_delivery"], delivered=False, days_late=9), ["D3-not-late-enough"]),
    # D7: not arrived; trace only after more than 7 days
    (dict(causes=["delayed_shipment"], delivered=False, days_late=2), ["D7-tracking"]),
    (dict(causes=["delayed_shipment"], delivered=False, days_late=None), ["D7-tracking"]),
    (dict(causes=["delayed_shipment"], delivered=False, days_late=9), ["D7-trace"]),
    (dict(causes=["delayed_shipment"], delivered=True), []),
    # no order: none of the order rows
    (dict(causes=["damaged_item", "late_delivery"], order=False), []),
    # D6 reasons
    (dict(churn="high"), ["D6"]),
    (dict(repeat=2), ["D6"]),
])
def test_rows_matching_the_facts(kw, expected):
    got = [r for r in matching(run_for(**kw)) if r not in ("D9", "D10")]
    assert got == expected


def test_d8_waits_for_the_photo():
    assert not [r for r in matching(run_for(causes=["damaged_item"], notes={"need_photo": "replacement"})) if r.startswith("D8")]


def test_d9_and_d10_only_when_nothing_was_done():
    assert "D10" in matching(run_for(causes=["other"])) and "D9" not in matching(run_for(causes=["other"]))
    assert "D9" in matching(run_for(sentiment="positive"))
    assert "D10" not in matching(run_for(causes=["other"], actions=[{"kind": "credit"}]))
    assert "D10" not in matching(run_for(causes=["other"], notes={"carrier_status": "in transit"}))


def test_promise_rows_list_their_items():
    p = [Promise(CREDIT, "Apply $10 credit", amount=10.0), Promise(CALLBACK, "Call back", due_on="2026-12-15"),
         Promise(REPLACEMENT_IF_LATE, "express replacement if not delivered", due_on="2026-12-16")]
    r = run_for(promises=p)
    assert len(r.view("unpaid_credit_promises")) == 1 and len(r.view("overdue_callbacks")) == 1
    assert len(r.view("conditional_replacements")) == 1


@pytest.mark.parametrize("kw, reasons", [
    (dict(notes={"unpaid_promise": True}), ["a promise we still can't keep"]),
    (dict(repeat=3, churn="high"), ["3 contacts on this order", "high churn risk"]),
])
def test_d6_reasons(kw, reasons):
    row = next(r for r in TABLE["rows"] if r["id"] == "D6")
    assert [m["reason"].format(**run_for(**kw).facts.as_dict()) for m in rules.matched_reasons(row, run_for(**kw).view)] \
        == reasons


# ---------------------------------------------------------------- handler branches the golden set doesn't reach

def decide(cid="C002", order_id="O1002", causes=("none",), sentiment="negative", promises=(), **order_facts):
    ev = make_event(cid, order_id)
    order = db.get_order(order_id)
    of = {"order_id": order_id, "amount": order["amount"], "delivered": True, "delivered_on": "2026-12-12",
          "days_late": 0, "fragile": False, "carrier_status": "delivered", **order_facts}
    ctx = {"customer": db.get_customer(cid), "order": order, "repeat_contacts": 1, "order_facts": of,
           "promises": list(promises)}
    s = {"root_causes": list(causes), "wants": ["acknowledgement"], "sentiment": sentiment, "churn_risk": "low",
         "urgency": "low"}
    wm = memory.WorkingMemory(ev)
    plan = workflow.decide_and_act(ev, ctx, s, [], wm, [])
    return plan, wm


def test_trace_records_the_table_version():
    _, wm = decide(sentiment="positive")
    assert wm.steps[0]["step"] == "Decision table" and TABLE["sha"] in wm.steps[0]["detail"]


def test_d10_routes_to_a_human():
    plan, _ = decide(causes=["other"])
    assert plan.rows == ["D10"] and [a["kind"] for a in plan.actions] == ["case"]
    assert workflow.lane(plan) == "needs_human"


def test_d7_tracking_only_opens_nothing():
    plan, _ = decide(causes=["delayed_shipment"], delivered=False, days_late=2, carrier_status="in transit")
    assert plan.rows == ["D7"] and plan.actions == [] and plan.notes["carrier_status"] == "in transit"
    assert workflow.lane(plan) == "auto_resolved"


def test_d3_explains_why_there_is_no_goodwill():
    plan, wm = decide(causes=["late_delivery"], days_late=2, sentiment="neutral")
    assert plan.rows == ["D3", "D9"] and plan.actions == []
    assert any("goodwill needs more than 3" in (s["why"] or "") for s in wm.steps)


def test_d11_not_due_yet_sends_nothing():
    p = Promise(REPLACEMENT_IF_LATE, "express replacement if not delivered", due_on="2026-12-25")
    plan, wm = decide(promises=[p], delivered=False, days_late=None)
    assert "D11" in plan.rows and not [a for a in plan.actions if a["kind"] == "replace"]
    assert any("not due yet" in s["step"] for s in wm.steps)


def test_d11_delivered_after_all_keeps_the_promise_without_shipping():
    p = Promise(REPLACEMENT_IF_LATE, "express replacement if not delivered", due_on="2026-12-15")
    plan, wm = decide(promises=[p])
    assert not [a for a in plan.actions if a["kind"] == "replace"]
    assert any("not needed" in s["step"] for s in wm.steps)
