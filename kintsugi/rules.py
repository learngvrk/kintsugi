"""The decision-table evaluator: reads rules/decision_table.yaml and walks its rows for one case.

The table is data (reviewed in pull requests like code); this module only knows how to check a condition and
call a handler. It never decides anything itself. See the header of the YAML file for the condition syntax.

    load()                         -> the table (cached), with its version hash
    holds(cond, view)              -> True/False for one `when` mapping (pure, unit-tested)
    evaluate(run, table=None)      -> runs every matching row's handler, in order; returns run.plan
"""
import hashlib
from functools import lru_cache
from pathlib import Path

import yaml

from . import config

TABLE_PATH = Path(__file__).resolve().parent.parent / "rules" / "decision_table.yaml"
_OPS = {
    "gt": lambda v, x: v is not None and v > x,
    "gte": lambda v, x: v is not None and v >= x,
    "lt": lambda v, x: v is not None and v < x,
    "lte": lambda v, x: v is not None and v <= x,
    "ne": lambda v, x: v != x,
    "is": lambda v, x: v is x,
    "has": lambda v, x: x in (v or ()),
}
TABLE_KEYS = {"version", "hit_policy", "thresholds", "rows"}
ROW_KEYS = {"id", "name", "says", "when", "unless", "any", "for_each", "do", "with", "supervisor_when"}


class TableError(ValueError):
    """The YAML table is malformed: unknown key, operator, fact or handler. Raised at load, not mid-case."""


def _const(x):
    """UPPER_CASE strings are thresholds from config.py, so the table and the code share one number."""
    if isinstance(x, str) and x.isupper() and hasattr(config, x):
        return getattr(config, x)
    return x


def check(value, expected):
    """One condition on one fact value."""
    if isinstance(expected, dict):
        (op, x), = expected.items()
        return _OPS[op](value, _const(x))
    if expected is None:
        return value is None
    if isinstance(expected, bool):
        return bool(value) is expected
    return value == _const(expected)


def holds(cond, view):
    """All keys of `cond` hold for `view` (a mapping or a callable name -> value). Empty or None holds."""
    get = view if callable(view) else view.get
    return all(check(get(k), v) for k, v in (cond or {}).items())


def row_matches(row, view):
    """A row matches when its `when` holds, its `unless` doesn't, one of its `any` entries holds, and (for a
    `for_each` row) there is at least one item."""
    get = view if callable(view) else view.get
    if row.get("for_each") and not get(row["for_each"]):
        return False
    if not holds(row.get("when"), view):
        return False
    if row.get("unless") and holds(row["unless"], view):
        return False
    if row.get("any") is not None:
        return bool(matched_reasons(row, view))
    return True


def matched_reasons(row, view):
    """For an `any` row: the entries whose `when` holds, each with its key and reason text."""
    return [{"key": e.get("key"), "reason": e["reason"]} for e in row.get("any") or [] if holds(e["when"], view)]


_WORDS = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<=", "ne": "is not", "is": "is exactly", "has": "has"}


def describe(cond):
    """A condition in words for the console: 'days_late > 3 (LATE_GOODWILL_AFTER_DAYS)', 'photo_attached: no'."""
    parts = []
    for fact, exp in (cond or {}).items():
        if isinstance(exp, dict):
            (op, x), = exp.items()
            val = f"{_const(x):g} ({x})" if isinstance(x, str) and x.isupper() else str(x).lower()
            parts.append(f"{fact} {_WORDS[op]} {val}")
        elif isinstance(exp, bool):
            parts.append(f"{fact}: {'yes' if exp else 'no'}")
        else:
            parts.append(f"{fact}: {'missing' if exp is None else exp}")
    return " and ".join(parts)


@lru_cache(maxsize=4)
def load(path=TABLE_PATH):
    text = Path(path).read_text()
    table = yaml.safe_load(text)
    table["sha"] = hashlib.sha256(text.encode()).hexdigest()[:8]
    validate(table)
    return table


def validate(table):
    """Fail fast on a typo in the table: unknown keys, operators or handlers, duplicate ids."""
    from . import handlers
    ids = set()
    if set(table) - TABLE_KEYS - {"sha"}:
        raise TableError(f"unknown top-level key(s) {sorted(set(table) - TABLE_KEYS - {'sha'})}")
    for name in _named_thresholds(table):
        if name not in (table.get("thresholds") or {}):
            raise TableError(f"threshold {name} is used but not listed under thresholds")
    if table.get("hit_policy") != "collect":
        raise TableError("only hit_policy: collect is supported")
    for row in table["rows"]:
        rid = row.get("id")
        if not rid or rid in ids:
            raise TableError(f"missing or duplicate row id: {rid!r}")
        ids.add(rid)
        if set(row) - ROW_KEYS:
            raise TableError(f"{rid}: unknown key(s) {sorted(set(row) - ROW_KEYS)}")
        if row.get("do") not in handlers.HANDLERS:
            raise TableError(f"{rid}: unknown handler {row.get('do')!r}")
        conds = [row.get("when"), row.get("unless")] + [e.get("when") for e in row.get("any") or []]
        for cond in filter(None, conds):
            for fact, exp in cond.items():
                if fact not in handlers.FACT_NAMES and not fact.startswith("plan."):
                    raise TableError(f"{rid}: unknown fact {fact!r}")
                if fact.startswith("plan.") and fact[5:] not in handlers.PLAN_FACTS:
                    raise TableError(f"{rid}: unknown plan fact {fact!r}")
                if isinstance(exp, dict) and (len(exp) != 1 or next(iter(exp)) not in _OPS):
                    raise TableError(f"{rid}: bad operator in {fact}: {exp}")
    return table


def _named_thresholds(table):
    """Every UPPER_CASE value a condition compares against."""
    names = set()
    for row in table["rows"]:
        conds = [row.get("when"), row.get("unless")] + [e.get("when") for e in row.get("any") or []]
        for cond in filter(None, conds):
            for exp in cond.values():
                x = next(iter(exp.values())) if isinstance(exp, dict) else exp
                if isinstance(x, str) and x.isupper():
                    names.add(x)
    return names


def evaluate(run, table=None):
    """Walk the rows in order. A `for_each` row runs once per item (a promise); an `any` row passes the reasons
    that held to its handler. Every handler writes its own reason into the decision trace."""
    from .handlers import HANDLERS
    table = table or load()
    run.wm.note("Decision table", f"rules/decision_table.yaml v{table['version']} ({table['sha']})",
                why=f"{len(table['rows'])} rows, every matching row runs in order")
    for row in table["rows"]:
        if not row_matches(row, run.view):
            continue
        handler = HANDLERS[row["do"]]
        if row.get("for_each"):
            for item in list(run.view(row["for_each"]) or []):
                handler(run, row, item)
        elif row.get("any") is not None:
            handler(run, row, matched_reasons(row, run.view))
        else:
            handler(run, row)
    return run.plan
