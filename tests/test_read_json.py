"""Reading the JSON answer of the LLM (llm.read_json), used by every live call that answers with JSON text."""
import pytest

from kintsugi import signals
from kintsugi.llm import read_json

ANSWER = '{"root_causes": ["none"], "risks": [{"topic": "none"}], "quote": "a } in a text"}'


@pytest.mark.parametrize("raw", [
    ANSWER,
    f"```json\n{ANSWER}\n```",
    f'No risk applies, so [{{"topic": "none"}}]. The {{order}} is clear.\n\n{ANSWER}',      # the live failure of 29 Dec 2026
    f'{ANSWER}\nI used {{"topic": "none"}} for the risks.',
    f'First try: {{"root_causes": ["other"]}}. Better:\n{ANSWER}',                           # the last answer counts
])
def test_the_answer_is_found_between_words(raw):
    data = read_json(raw, "root_causes", "signals")
    assert data["root_causes"] == ["none"] and data["quote"] == "a } in a text"


@pytest.mark.parametrize("raw", ["", "I can't tell.", ANSWER[:-20], '{"topic": "none"}', "{{{"])
def test_no_complete_answer_is_an_error_and_never_a_guess(raw):
    with pytest.raises(ValueError, match="signals"):
        read_json(raw, "root_causes", "signals")


def test_the_first_read_uses_it(monkeypatch):
    from types import SimpleNamespace
    from kintsugi import clock, llm
    text = ('Risks: {"topic": "none"}\n{"sentiment": "neutral", "strength": 1, "root_causes": ["none"], "wants": ["nothing"],'
            ' "urgency": "low", "churn_risk": "low"}')
    monkeypatch.setattr(llm, "chat", lambda: SimpleNamespace(invoke=lambda prompt: SimpleNamespace(text=text)))
    assert signals._live("Thanks!", clock.today())["sentiment"] == "neutral"
