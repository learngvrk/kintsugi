"""Loads the golden cases from golden/cases.yaml. The cases are data: edit the YAML, not this file.

The file is read again on every access to GOLDEN or load(), so a change shows up in the next run.
"""
from pathlib import Path

import yaml

PATH = Path(__file__).parent / "golden" / "cases.yaml"
REQUIRED = ("id", "customer_id", "order_id", "trigger", "text", "expect_lane", "expect_actions", "expect_email")


def load(path=PATH):
    data = yaml.safe_load(Path(path).read_text()) or {}
    cases = data.get("cases") or []
    seen = set()
    for c in cases:
        missing = [k for k in REQUIRED if k not in c]
        if missing:
            raise ValueError(f"golden case {c.get('id', '?')}: missing {', '.join(missing)}")
        if c["id"] in seen:
            raise ValueError(f"golden case {c['id']}: duplicate id")
        seen.add(c["id"])
    return cases


def __getattr__(name):
    if name == "GOLDEN":
        return load()
    raise AttributeError(name)
