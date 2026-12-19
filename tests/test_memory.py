from kintsugi import database as db, memory
from conftest import FIXED_NOW, make_event


def test_trace_ids_round_trip():
    assert memory.trace_id(7) == "T-0007"
    assert memory.event_id_from_trace("T-0007") == 7
    assert memory.event_id_from_trace("t1") == 1
    assert memory.event_id_from_trace("none") is None


def _result(actions, sentiment="negative", lane="actions_created", causes=("late_delivery",)):
    return {"actions": actions, "signals": {"sentiment": sentiment, "root_causes": list(causes)}, "lane": lane}


def test_episode_line_is_one_short_line():
    ev = {"id": 3, "order_id": "O1002"}
    line = memory.episode_line(ev, _result([{"kind": "credit", "amount": 10.0}]), channel="call", who="Marcus")
    assert line == ("Marcus, O1002: late delivery after call. Did: credit $10. Outcome: follow-up opened. "
                    "Trace T-0003.")
    assert memory.approx_tokens(line) < 40


def test_routine_positive_feedback_is_not_remembered():
    assert not memory.worth_keeping(_result([], sentiment="positive"))
    assert memory.worth_keeping(_result([], sentiment="negative"))
    assert memory.worth_keeping(_result([{"kind": "case"}], sentiment="positive"))


def test_write_and_read_episodes_per_account():
    ev = make_event("C002", "O1002")
    acts = [{"kind": "credit", "amount": 10.0, "status": "executed", "credit_type": "goodwill"}]
    assert memory.write_episode(ev, _result(acts), who="Marcus")
    eps = memory.recent_episodes(db.account_of("C007"))     # Sara: same account as Marcus
    assert len(eps) == 1 and eps[0]["credits"] == 1 and eps[0]["created_at"].startswith("2026-12-19")
    assert memory.goodwill_in_episodes(eps) == 1
    assert memory.goodwill_in_episodes(eps, customer_id="C007") == 0


def test_goodwill_outside_the_window_is_not_counted():
    old = [{"credits": 1, "created_at": "2026-10-01T10:00:00", "customer_id": "C002"}]
    assert memory.goodwill_in_episodes(old) == 0


def test_working_memory_saves_the_trace_in_order():
    ev = make_event()
    wm = memory.WorkingMemory(ev)
    wm.note("Trigger", "survey")
    wm.note("Decide (D3): goodwill credit", "$15", why="late delivery", data={"x": 1})
    assert wm.remember("k", 5) == 5 and wm.facts["k"] == 5
    assert wm.as_pairs()[1] == ("Decide (D3): goodwill credit", "$15  (why: late delivery)")
    wm.save("auto_resolved", "mock", "v2")
    steps = memory.get_trace(ev["id"])
    assert [s["step_no"] for s in steps] == [1, 2] and steps[1]["data_json"] == '{"x": 1}'
    assert steps[0]["created_at"] == FIXED_NOW.isoformat(timespec="seconds")
