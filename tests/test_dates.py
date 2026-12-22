"""The customer's words for a date, resolved in code (kintsugi/dates.py). The LLM only copies the phrase."""
from datetime import date

import pytest

from kintsugi import dates

TUE = date(2026, 12, 22)     # the first live run was on a Tuesday


@pytest.mark.parametrize("phrase, expected", [
    ("next Friday", date(2026, 12, 25)),            # live run: the LLM said Wednesday 23 Dec
    ("before my trip next friday", date(2026, 12, 25)),
    ("by Friday", date(2026, 12, 25)),
    ("on Tuesday", date(2026, 12, 29)),             # a weekday is always the NEXT one, never today
    ("this weekend", date(2026, 12, 26)),
    ("today", TUE), ("tonight", TUE), ("tomorrow", date(2026, 12, 23)),
    ("in 3 days", date(2026, 12, 25)), ("next week", date(2026, 12, 29)),
    ("before Christmas", date(2026, 12, 25)), ("for New Year's", date(2027, 1, 1)),
    ("28 Dec", date(2026, 12, 28)), ("December 28th", date(2026, 12, 28)), ("28th of December", date(2026, 12, 28)),
    ("Jan 3", date(2027, 1, 3)), ("by the 30th", date(2026, 12, 30)), ("by the 5th", date(2027, 1, 5)),
    ("2027-01-04", date(2027, 1, 4)),
    ("28/12", None), ("soon", None), ("ASAP", None), ("", None), (None, None), ("31 Feb", None),
])
def test_resolve(phrase, expected):
    assert dates.resolve(phrase, TUE) == expected


@pytest.mark.parametrize("text, phrase", [
    ("My jacket still hasn't shown up and I fly to Oslo next Friday.", "next Friday"),
    ("Need it before Christmas please", "before Christmas"),
    ("The socks arrived late.", ""),
])
def test_find_phrase(text, phrase):
    assert dates.find_phrase(text).lower().endswith(phrase.lower().replace("before ", "")) if phrase else \
        dates.find_phrase(text) == ""
