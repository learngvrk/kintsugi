"""One source for the business numbers: rules/policy.yaml (+ the decision-table thresholds). The code reads them
through POLICY, and the policy text the LLM retrieves is rendered from them, so the two can't disagree."""
import re

import pytest

from kintsugi import guardrails, retrieval
from kintsugi.policy import POLICY, load
from kintsugi.settings import ROOT, load as load_settings

POLICY_TEXT = (ROOT / "knowledge" / "policies.md").read_text()


def test_numbers_load():
    assert POLICY.tier_limit("Gold", "refund") == 200 and POLICY.tier_limit("Silver", "replace") == 100
    assert POLICY.tier_limit("Platinum", "credit") == POLICY.tier_limit("Bronze", "credit")   # unknown -> lowest
    assert POLICY.goodwill_for("Silver") == 15 and POLICY.goodwill_cap == 1 and POLICY.goodwill_window_days == 30
    assert POLICY.thresholds["PHOTO_REQUIRED_ABOVE"] == 10.0 and POLICY.thresholds["LATE_GOODWILL_AFTER_DAYS"] == 3


@pytest.mark.parametrize("item, fragile", [("Ceramic mug set", True), ("Glass vase", True), ("Running shoes", False)])
def test_fragile(item, fragile):
    assert POLICY.is_fragile(item) is fragile


def test_the_policy_text_has_no_hard_typed_amounts():
    """Every dollar amount in the text the LLM reads must come from rules/, never be typed by hand."""
    assert not re.findall(r"\$\d", POLICY_TEXT), "write ${goodwill.Gold} etc., not a number"


def test_every_placeholder_in_the_policy_text_is_known():
    POLICY.render(POLICY_TEXT)                         # raises on an unknown {name}


def test_unknown_placeholder_is_an_error():
    with pytest.raises(KeyError, match="goodwill.Platinum"):
        POLICY.render("Platinum gets ${goodwill.Platinum}")


def test_the_llm_reads_the_numbers_the_code_enforces():
    text = " ".join(c["text"] for c in retrieval.load_chunks())
    assert "Gold $25, Silver $15, Bronze $10" in text
    assert f"Gold limit is ${POLICY.tier_limit('Gold', 'refund')}" in text
    assert "above $10 needs a photo" in text and "{" not in text


def test_a_change_in_rules_reaches_both_the_code_and_the_text(tmp_path):
    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    for name in ("policy.yaml", "decision_table.yaml"):
        (rules_dir / name).write_text((ROOT / "rules" / name).read_text())
    p = rules_dir / "policy.yaml"
    p.write_text(p.read_text().replace("amount: {Gold: 25,", "amount: {Gold: 30,"))
    pol = load(rules_dir)
    assert pol.goodwill_for("Gold") == 30 and "Gold $30" in pol.render(POLICY_TEXT)


def test_guardrail_reads_the_same_limits():
    assert guardrails.limit_gate("Silver", "refund", 75) == ("auto", 75)
    assert guardrails.limit_gate("Silver", "refund", 76) == ("needs_approval", 75)


# ---------------------------------------------------------------- settings (environment only)

def test_mock_only_on_purpose():
    assert load_settings(["mock"], {}).mock and load_settings(["--mock"], {}).mock
    assert load_settings([], {"KINTSUGI_MODE": "mock"}).mock
    assert not load_settings([], {}).mock                              # live is the default


def test_mode_label_and_missing_keys():
    live = load_settings([], {"QDRANT_URL": "http://localhost:6333"})
    assert live.mode_label() == "LIVE (Groq + Qdrant (local))" and live.missing_live_keys() == ["GROQ_API_KEY"]
    assert load_settings(["mock"], {}).missing_live_keys() == []
