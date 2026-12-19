"""Mock-mode stand-ins for the LLM signals step and for Qdrant: keyword rules and BM25."""
import pytest

from kintsugi import retrieval
from kintsugi.signals import _mock, extract


def test_extract_uses_the_offline_rules_in_mock_mode():
    assert extract("Great service, thanks!", 5) == _mock("Great service, thanks!", 5)


def test_positive_feedback():
    s = _mock("Great service, the chat agent was super quick. Thanks!", 5)
    assert s["sentiment"] == "positive" and s["root_causes"] == ["none"] and s["wants"] == ["nothing"]


def test_late_delivery_with_churn_risk():
    s = _mock("Shoes came late AND I never got the $10 credit I was promised. Thinking of shopping elsewhere.", 1)
    assert s["sentiment"] == "negative"
    assert {"late_delivery", "broken_promise"} <= set(s["root_causes"])
    assert s["churn_risk"] == "high" and s["urgency"] == "high" and "credit" in s["wants"]


@pytest.mark.parametrize("text, cause", [
    ("Two mugs were broken.", "damaged_item"),
    ("The headphones still crackle.", "defective_item"),
    ("Jacket is still not here.", "delayed_shipment"),
])
def test_root_cause_keywords(text, cause):
    assert cause in _mock(text, 2)["root_causes"]


def test_survey_score_moves_sentiment():
    assert _mock("ok", 1)["sentiment"] == "negative"
    assert _mock("ok", 5)["sentiment"] == "positive"


def test_known_gap_cracked_is_not_in_the_word_list():
    """G08 in the golden set: 'cracked' scores neutral in mock mode. Kept visible on purpose (a talking point);
    when the word list is fixed, update this test and the golden xfail together."""
    assert _mock("My phone case arrived cracked, can I get a refund?", None)["sentiment"] == "neutral"


def test_tokenize_drops_stop_words_and_keeps_amounts():
    assert retrieval.tokenize("The refund of $10 is late") == ["refund", "$10", "late"]


def test_chunks_are_one_per_heading():
    titles = [c["title"] for c in retrieval.load_chunks()]
    assert "Refund policy" in titles and "Goodwill credits on business accounts" in titles
    assert len(titles) == len(set(titles))


def test_bm25_ranks_the_matching_document_first():
    bm = retrieval.BM25(["refund to the original payment method", "late delivery goodwill credit"])
    s = bm.score("late delivery")
    assert s[1] > s[0] == 0


def test_policy_search_finds_the_right_policy():
    hits = retrieval.search_policy("goodwill credit business account profile", k=1)
    assert hits[0]["title"] == "Goodwill credits on business accounts"
    assert retrieval.LAST_SOURCE["source"] == "bm25-mock"


def test_policy_search_returns_nothing_for_unrelated_words():
    assert retrieval.search_policy("zebra xylophone", k=3) == []
