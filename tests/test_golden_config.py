import pytest

import golden_dataset


def test_cases_load_from_yaml():
    cases = golden_dataset.load()
    assert cases and all("id" in c for c in cases)
    assert golden_dataset.GOLDEN == cases


def test_missing_field_is_refused(tmp_path):
    p = tmp_path / "cases.yaml"
    p.write_text("cases:\n- id: X1\n  text: hi\n")
    with pytest.raises(ValueError, match="X1: missing"):
        golden_dataset.load(p)


def test_duplicate_id_is_refused(tmp_path):
    case = ("- {id: X1, customer_id: C1, order_id: O1, trigger: email, text: hi, "
            "expect_lane: auto_resolved, expect_actions: [], expect_email: thanks}\n")
    p = tmp_path / "cases.yaml"
    p.write_text("cases:\n" + case + case)
    with pytest.raises(ValueError, match="duplicate"):
        golden_dataset.load(p)


def test_read_only_query_reads_and_refuses_writes(tmp_path):
    import sqlite3
    from kintsugi import database as db
    p = tmp_path / "x.db"
    c = sqlite3.connect(p); c.execute("CREATE TABLE t(a)"); c.execute("INSERT INTO t VALUES (1)"); c.commit(); c.close()
    cols, rows = db.read_only_query("SELECT a FROM t;", p)
    assert cols == ["a"] and rows == [(1,)]
    with pytest.raises(sqlite3.OperationalError):
        db.read_only_query("DELETE FROM t", p)
    assert db.read_only_query("SELECT count(*) FROM t", p)[1] == [(1,)]
