"""The one place the code asks for the current time, so a test can fix "now" (monkeypatch clock.now)."""
from datetime import datetime


def now() -> datetime:
    return datetime.now()


def today():
    return now().date()
