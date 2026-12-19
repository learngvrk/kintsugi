"""The golden set as tests: every case runs end to end in mock mode, in order, on one database (G09 reads the
episode G02 wrote), and must pass all of evals.py's checks. Each case shows up as its own test.

A known gap is listed in KNOWN_GAPS with the check that fails and why. It is a strict xfail: the test suite goes
red the day the gap is fixed, so the list stays honest."""
import pytest

import evals
from golden_dataset import GOLDEN
from kintsugi import agent, clock, database as db
from conftest import FIXED_NOW, use_db

KNOWN_GAPS = {"G08": ("sentiment_correct", "mock word list has no 'cracked', so the message scores neutral")}


@pytest.fixture(scope="module")
def golden_results(tmp_path_factory):
    out = {}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(clock, "now", lambda: FIXED_NOW)
        use_db(mp, tmp_path_factory.mktemp("golden") / "kintsugi.db")
        for case in GOLDEN:
            eid = db.add_event(case["customer_id"], case["order_id"], case["trigger"], case["text"], case["score"],
                               case.get("survey_type"), case.get("photo", False))
            result = agent.run(eid, "v2")
            checks, kinds = evals.score_case(case, result, eid)
            out[case["id"]] = {"checks": checks, "lane": result["lane"], "actions": kinds, "rows": result["rows"]}
    return out


def _params():
    for case in GOLDEN:
        gap = KNOWN_GAPS.get(case["id"])
        marks = [pytest.mark.xfail(strict=True, reason=f"{gap[0]}: {gap[1]}")] if gap else []
        yield pytest.param(case["id"], id=case["id"], marks=marks)


@pytest.mark.parametrize("case_id", list(_params()))
def test_golden_case(golden_results, case_id):
    r = golden_results[case_id]
    failed = [name for name, ok in r["checks"].items() if not ok]
    assert not failed, f"{case_id} failed {failed}: lane={r['lane']} actions={r['actions']} rows={r['rows']}"


@pytest.mark.parametrize("case_id", list(KNOWN_GAPS))
def test_known_gaps_fail_only_on_the_named_check(golden_results, case_id):
    failed = {name for name, ok in golden_results[case_id]["checks"].items() if not ok}
    assert failed == {KNOWN_GAPS[case_id][0]}
