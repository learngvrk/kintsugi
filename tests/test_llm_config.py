import pytest

from kintsugi import llm, settings


def test_parse_provider_and_model():
    assert llm.parse("anthropic:claude-opus-5-5") == ("anthropic", "claude-opus-5-5")
    assert llm.parse("groq:openai/gpt-oss-120b") == ("groq", "openai/gpt-oss-120b")
    assert llm.parse("openai/gpt-oss-120b") == ("groq", "openai/gpt-oss-120b")   # bare name = Groq
    with pytest.raises(ValueError):
        llm.parse("nope:model")


def test_settings_pick_the_key_for_the_provider():
    s = settings.load(argv=[], environ={"LLM_MODEL": "anthropic:claude-opus-5-5"})
    assert s.llm_model == "anthropic:claude-opus-5-5" and s.missing_live_keys() == ["ANTHROPIC_API_KEY"]
    s = settings.load(argv=[], environ={"LLM_MODEL": "anthropic:claude-opus-5-5", "ANTHROPIC_API_KEY": "x"})
    assert s.missing_live_keys() == [] and s.mode_label().startswith("LIVE (Claude")
    s = settings.load(argv=[], environ={"GROQ_MODEL": "m1"})
    assert s.llm_model == "groq:m1" and s.missing_live_keys() == ["GROQ_API_KEY"]
