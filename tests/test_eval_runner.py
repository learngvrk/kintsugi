"""Design-review step 3: evals never touch the demo database, the squad's messages file is checked before any LLM
call, and every results file records the versions that produced it."""
import json

import pytest
import yaml

import evals
from kintsugi import database as db


def test_use_db_switches_and_restores_the_database(tmp_path):
    demo = db.DB_PATH
    with db.use_db(tmp_path / "other.db") as p:
        assert db.DB_PATH == p
        db.init_db()
    assert db.DB_PATH == demo and (tmp_path / "other.db").exists()


def test_golden_evals_leave_the_demo_data_alone(tmp_path):
    eid = db.add_event("C006", "O1006", "survey", "Great, thanks!", 5)       # something in the demo database
    df = evals.run_evals(runs=1, db_path=tmp_path / "evals.db")
    assert len(df) == len(evals.GOLDEN)
    assert db.get_event(eid) is not None                                     # still there: nothing was wiped


def _write(tmp_path, items):
    p = tmp_path / "messages.yaml"
    p.write_text(yaml.safe_dump(items))
    return p


GOOD = {"id": "T-01", "author": "Test", "customer_id": "C005", "order_id": "O1005", "trigger": "email",
        "text": "My jacket still hasn't come and I fly next Friday.", "expect_lane": "needs_human"}


@pytest.mark.parametrize("name", ["messages.yaml", "axial_cases.yaml"])
def test_load_messages_accepts_the_files_in_git(tmp_path, name):
    items = evals.load_messages(evals.ROOT / "live_tests" / name, db_path=tmp_path / "e.db")
    assert items and all(m["id"] for m in items)


@pytest.mark.parametrize("change, problem", [
    ({"customer_id": "C999"}, "unknown customer_id"),
    ({"order_id": "O1001"}, "does not belong"),
    ({"trigger": "chat"}, "trigger must be"),
    ({"trigger": "survey"}, "needs a score"),
    ({"expect_lane": "done"}, "is not a lane"),
    ({"txt": "typo"}, "unknown field"),
])
def test_load_messages_rejects_mistakes_before_any_llm_call(tmp_path, change, problem):
    with pytest.raises(ValueError, match=problem):
        evals.load_messages(_write(tmp_path, [{**GOOD, **change}]), db_path=tmp_path / "e.db")


def test_run_messages_keeps_what_a_reviewer_needs(tmp_path):
    out = evals.run_messages([GOOD, {**GOOD, "id": "T-02"}], db_path=tmp_path / "e.db")
    r = out[0]
    assert r["lane"] == "needs_human" and r["lane_as_expected"] is True
    assert r["email"] and r["trace"] and r["rows"] and r["open_code"] == ""
    assert out[1]["actions"] == r["actions"]          # fresh data per message: the second gets the same treatment


def test_results_file_records_the_versions(tmp_path):
    path = evals.save_results("golden", {"scores": {"pass": 100.0}}, results_dir=tmp_path)
    data = json.loads(path.read_text())
    assert path.name.endswith("-mock-golden.json")
    assert set(data["versions"]) == {"git_commit", "mode", "model", "prompts", "policy", "decision_table",
                                     "agent_behind"}
    assert data["versions"]["model"] == "mock" and data["scores"] == {"pass": 100.0}
