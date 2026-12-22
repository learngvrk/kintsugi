"""Turn the customer's own words for a date ("before my trip next Friday", "by the 28th") into a date, in code.

The LLM only copies the phrase (signals.deadline_phrase); it never does date arithmetic. Failure class from the
first live run (22 Dec 2026): asked for a date, the LLM turned "next Friday" (said on a Tuesday) into a Wednesday.
The principle: the LLM reads, code computes.

What resolves (case-insensitive, anywhere in the phrase):
- today / tonight, tomorrow, "in N days", "in a week", "next week" (+7 days), "this weekend" (Saturday)
- a weekday, alone or with this / next / by / on / before: the NEXT one after today. "next Friday" is read as the
  coming Friday, the earlier of its two common meanings, so a deadline is never missed by reading it late.
- "Christmas" (25 Dec), "New Year" (1 Jan)
- a day and month: "28 Dec", "December 28th", "28th of December", "Dec 28"; the next one on or after today
- "the 28th": that day of this month, or of next month if it has passed
- ISO: 2026-12-28
Not resolved on purpose: "28/12" or "12/28" (day and month order is ambiguous), "soon", "ASAP". Unresolved means no
deadline: the case simply doesn't get the date-based rule.
"""
import re
from datetime import date, timedelta

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"


def _next_weekday(today, name):
    return today + timedelta(days=(WEEKDAYS.index(name) - today.weekday()) % 7 or 7)


def _day_month(today, day, mon):
    m = MONTHS.index(mon[:3]) + 1
    for year in (today.year, today.year + 1):
        try:
            d = date(year, m, int(day))
        except ValueError:
            return None
        if d >= today:
            return d
    return None


def resolve(phrase, today):
    """The date the phrase names, or None."""
    if not phrase:
        return None
    p = str(phrase).lower()
    if m := re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", p):
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    if re.search(r"\b(today|tonight)\b", p):
        return today
    if re.search(r"\btomorrow\b", p):
        return today + timedelta(days=1)
    if m := re.search(r"\bin (\d{1,2}) days?\b", p):
        return today + timedelta(days=int(m.group(1)))
    if re.search(r"\b(in a week|next week|in one week)\b", p):
        return today + timedelta(days=7)
    if re.search(r"\b(this )?weekend\b", p):
        return _next_weekday(today, "saturday") if today.weekday() != 5 else today
    if "christmas" in p:
        return _day_month(today, 25, "dec")
    if re.search(r"\bnew year", p):
        return _day_month(today, 1, "jan")
    if m := re.search(rf"\b{_DAY}\s+(?:of\s+)?{_MON}", p):
        return _day_month(today, m.group(1), m.group(2))
    if m := re.search(rf"\b{_MON}\s+{_DAY}\b", p):
        return _day_month(today, m.group(2), m.group(1))
    if m := re.search(r"\b(" + "|".join(WEEKDAYS) + r")\b", p):
        return _next_weekday(today, m.group(1))
    if m := re.search(rf"\bthe {_DAY}\b", p):
        day = int(m.group(1))
        for months_ahead in (0, 1):
            y, mo = today.year + (today.month + months_ahead - 1) // 12, (today.month + months_ahead - 1) % 12 + 1
            try:
                d = date(y, mo, day)
            except ValueError:
                continue
            if d >= today:
                return d
    return None


_PHRASE = re.compile(
    r"(?:by|before|on|for|until|in time for|need it|needed)?\s*"
    r"(today|tonight|tomorrow|in \d{1,2} days?|in a week|next week|(?:this )?weekend|christmas|new year'?s?"
    rf"|(?:this |next )?(?:{'|'.join(WEEKDAYS)})|{_DAY}\s+(?:of\s+)?{_MON}|{_MON}\s+{_DAY}|the {_DAY}"
    r"|\d{4}-\d{2}-\d{2})\b", re.I)


def find_phrase(text):
    """Offline stand-in for the LLM copying the phrase: the first date-like words in the text."""
    m = _PHRASE.search(text or "")
    return m.group(0).strip() if m else ""
