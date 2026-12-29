"""The decision-table evaluator: reads rules/decision_table.yaml and walks its rows for one case.

The table is data (reviewed in pull requests like code); this module only knows how to check a condition and
call a handler. It never decides anything itself. See the header of the YAML file for the condition syntax.

    load()                         -> the table (read once per process), with its version hash
    holds(cond, view, thresholds)  -> True/False for one `when` mapping (pure, unit-tested)
    evaluate(run, table=None)      -> runs every matching row's handler, in order; returns run.plan

UPPER_CASE values in a condition are names from the table's own `thresholds:` block: the numbers live there, once.
"""
import hashlib
import itertools
import string
from pathlib import Path

import yaml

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
ROW_KEYS = {"id", "scope", "name", "says", "when", "unless", "any", "for_each", "do", "with", "supervisor_when"}


class TableError(ValueError):
    """The YAML table is malformed: unknown key, operator, fact or handler. Raised at load, not mid-case."""


def _is_name(x):
    return isinstance(x, str) and x.isupper()


def _thresholds(thresholds):
    """The thresholds to compare against: the given ones, else the current table's."""
    return load()["thresholds"] if thresholds is None else thresholds


def _const(x, thresholds):
    """An UPPER_CASE string is a threshold name from the table's `thresholds:` block."""
    if _is_name(x):
        if x not in thresholds:
            raise TableError(f"threshold {x} is not listed under thresholds")
        return thresholds[x]
    return x


def check(value, expected, thresholds=None):
    """One condition on one fact value."""
    if isinstance(expected, dict):
        (op, x), = expected.items()
        return _OPS[op](value, _const(x, _thresholds(thresholds)))
    if expected is None:
        return value is None
    if isinstance(expected, bool):
        return bool(value) is expected
    return value == _const(expected, _thresholds(thresholds))


def holds(cond, view, thresholds=None):
    """All keys of `cond` hold for `view` (a mapping or a callable name -> value). Empty or None holds."""
    get = view if callable(view) else view.get
    t = _thresholds(thresholds) if cond else {}
    return all(check(get(k), v, t) for k, v in (cond or {}).items())


def row_matches(row, view, thresholds=None):
    """A row matches when its `when` holds, its `unless` doesn't, one of its `any` entries holds, and (for a
    `for_each` row) there is at least one item."""
    get = view if callable(view) else view.get
    t = _thresholds(thresholds)
    if row.get("for_each") and not get(row["for_each"]):
        return False
    if not holds(row.get("when"), view, t):
        return False
    if row.get("unless") and holds(row["unless"], view, t):
        return False
    if row.get("any") is not None:
        return bool(matched_reasons(row, view, t))
    return True


def matched_reasons(row, view, thresholds=None):
    """For an `any` row: the entries whose `when` holds, each with its key and reason text."""
    t = _thresholds(thresholds)
    return [{"key": e.get("key"), "reason": e["reason"]} for e in row.get("any") or [] if holds(e["when"], view, t)]


_WORDS = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<=", "ne": "is not", "is": "is exactly", "has": "has"}


def describe(cond, thresholds=None):
    """A condition in words for the console: 'days_late > 3 (LATE_GOODWILL_AFTER_DAYS)', 'photo_attached: no'."""
    parts = []
    for fact, exp in (cond or {}).items():
        if isinstance(exp, dict):
            (op, x), = exp.items()
            val = f"{_const(x, _thresholds(thresholds)):g} ({x})" if _is_name(x) else str(x).lower()
            parts.append(f"{fact} {_WORDS[op]} {val}")
        elif isinstance(exp, bool):
            parts.append(f"{fact}: {'yes' if exp else 'no'}")
        else:
            parts.append(f"{fact}: {'missing' if exp is None else exp}")
    return " and ".join(parts)


_CACHE = {}


def load(path=TABLE_PATH):
    """The table, validated. Read once per process and cached: the rows, the trace and the policy text the LLM reads
    (rendered from the same thresholds at start) always agree. Restart the app to pick up an edit; every trace
    records the table's sha, so a run can always be matched to the table it used."""
    path = Path(path).resolve()
    if path in _CACHE:
        return _CACHE[path]
    text = path.read_text()
    table = yaml.safe_load(text)
    table["sha"] = hashlib.sha256(text.encode()).hexdigest()[:8]
    validate(table)
    _CACHE[path] = table
    return table


def _reason_fields(text):
    return {name.split(".")[0].split("[")[0] for _, name, _, _ in string.Formatter().parse(text) if name is not None}


def validate(table):
    """Fail fast on a typo in the table: unknown keys, operators, facts or handlers, duplicate ids, thresholds
    that are not numbers, missing `with:` settings or reason fields. Everything a handler or the console reads
    from a row is checked here, so nothing in the table can fail mid-case."""
    from . import handlers
    ids = set()
    if set(table) - TABLE_KEYS - {"sha"}:
        raise TableError(f"unknown top-level key(s) {sorted(set(table) - TABLE_KEYS - {'sha'})}")
    thresholds = table.get("thresholds") or {}
    for name, value in thresholds.items():
        if not _is_name(name):
            raise TableError(f"threshold name {name!r} must be UPPER_CASE")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TableError(f"threshold {name} must be a number, not {value!r}")
        if name.endswith("_DAYS") and not isinstance(value, int):
            raise TableError(f"threshold {name} counts whole days: {value!r} is not an integer")
    for name in _named_thresholds(table):
        if name not in thresholds:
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
        if row.get("scope") not in ("case", "order"):
            raise TableError(f"{rid}: scope must be case or order")
        for key in ("name", "says"):
            if not isinstance(row.get(key), str) or not row[key].strip():
                raise TableError(f"{rid}: missing {key}")
        if row.get("do") not in handlers.HANDLERS:
            raise TableError(f"{rid}: unknown handler {row.get('do')!r}")
        missing = handlers.REQUIRED_WITH.get(row["do"], set()) - set(row.get("with") or {})
        if missing:
            raise TableError(f"{rid}: handler {row['do']} needs with: {sorted(missing)}")
        if row.get("for_each") is not None and row["for_each"] not in handlers.FACT_NAMES:
            raise TableError(f"{rid}: unknown for_each fact {row['for_each']!r}")
        if row.get("any") is not None:
            if not isinstance(row["any"], list) or not row["any"]:
                raise TableError(f"{rid}: any must be a non-empty list")
            for e in row["any"]:
                if not isinstance(e, dict) or not isinstance(e.get("reason"), str) or not isinstance(e.get("when"), dict):
                    raise TableError(f"{rid}: every any entry needs a reason and a when mapping: {e!r}")
                try:
                    unknown = _reason_fields(e["reason"]) - handlers.REASON_FIELDS
                except ValueError as err:
                    raise TableError(f"{rid}: bad reason text {e['reason']!r}: {err}") from None
                if unknown:
                    raise TableError(f"{rid}: reason names unknown fact(s) {sorted(unknown)}: {e['reason']!r}")
        for key in ("when", "unless"):
            if row.get(key) is not None and not isinstance(row[key], dict):
                raise TableError(f"{rid}: {key} must be a mapping")
        conds = [row.get("when"), row.get("unless")] + [e.get("when") for e in row.get("any") or []]
        for cond in filter(None, conds):
            for fact, exp in cond.items():
                if fact not in handlers.FACT_NAMES and not fact.startswith("plan."):
                    raise TableError(f"{rid}: unknown fact {fact!r}")
                if fact.startswith("plan.") and fact[5:] not in handlers.PLAN_FACTS:
                    raise TableError(f"{rid}: unknown plan fact {fact!r}")
                if isinstance(exp, dict) and (len(exp) != 1 or next(iter(exp)) not in _OPS):
                    raise TableError(f"{rid}: bad operator in {fact}: {exp}")
    if [scope for scope, _ in itertools.groupby(r["scope"] for r in table["rows"])].count("order") > 1:
        raise TableError("the rows with scope: order must be one block")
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
    """Walk the rows in order; the block of `scope: order` rows once for each order in the message. A `for_each` row runs once per item (a promise); an `any` row passes the reasons
    that held to its handler. Every handler writes its own reason into the decision trace."""
    from . import per_order
    table = table or load()
    t = run.thresholds = table.get("thresholds") or {}
    run.wm.note("Decision table", f"rules/decision_table.yaml v{table['version']} ({table['sha']})",
                why=f"{len(table['rows'])} rows, every matching row runs in order")
    for scope, rows in itertools.groupby(table["rows"], key=lambda r: r["scope"]):
        rows = list(rows)
        for one in per_order.runs(run) if scope == "order" else [run]:
            if one.own_order:
                run.wm.note(f"Rules for order {one.order['id']}", f"{one.order['item']}: causes={sorted(one.causes)}, "
                            f"wants={list(one.facts.wants)}", why="this message is about more than one order; each order "
                            "gets its own run of the order rules")
            for row in rows:
                _run_row(one, row, t)
    return run.plan


def _run_row(run, row, t):
    from .handlers import HANDLERS
    if not row_matches(row, run.view, t):
        return
    handler = HANDLERS[row["do"]]
    if row.get("for_each"):
        for item in list(run.view(row["for_each"]) or []):
            handler(run, row, item)
    elif row.get("any") is not None:
        handler(run, row, matched_reasons(row, run.view, t))
    else:
        handler(run, row)
