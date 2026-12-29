"""The one place that builds the chat model (live mode). Every LLM call in Kintsugi goes through chat(), so the
provider, the model, the timeout, the retries and the backup are set once.

Which model runs is configuration, not code: LLM_MODEL in .env, as "<provider>:<model>", for example
  LLM_MODEL=anthropic:claude-opus-5-5     (needs ANTHROPIC_API_KEY)
  LLM_MODEL=groq:openai/gpt-oss-120b      (needs GROQ_API_KEY; the default)
LLM_BACKUP_MODEL (same format) is tried when a call still fails after its retries. For Groq, GROQ_API_KEY_2 is
also used as a backup on the same model.
"""
import json

from .settings import SETTINGS

TIMEOUT_SECONDS = 60   # a hung call fails the run (the case goes to a human) instead of hanging the app
MAX_RETRIES = 2        # the client retries rate limits and network errors with backoff
PROVIDERS = ("groq", "anthropic")


def parse(spec):
    """'anthropic:claude-opus-5-5' -> ('anthropic', 'claude-opus-5-5'). A bare model name means Groq."""
    provider, sep, model = (spec or "").partition(":")
    if not sep:
        provider, model = "groq", spec
    provider = provider.strip().lower()
    if provider not in PROVIDERS or not model.strip():
        raise ValueError(f"LLM model {spec!r}: use <provider>:<model> with provider one of {', '.join(PROVIDERS)}")
    return provider, model.strip()


def _build(spec, api_key=None, temperature=0):  # pragma: no cover - needs a key
    provider, model = parse(spec)
    if provider == "groq":
        from langchain_groq import ChatGroq
        return ChatGroq(model=model, api_key=api_key or SETTINGS.groq_api_key, temperature=temperature,
                        timeout=TIMEOUT_SECONDS, max_retries=MAX_RETRIES)
    from langchain_anthropic import ChatAnthropic
    # Claude 5.x: thinking can't be turned off and sampling parameters are rejected, so no temperature. Effort is
    # the depth control (LLM_EFFORT). Server-side fallback retries a classifier refusal on another model.
    return ChatAnthropic(model=model, api_key=api_key or SETTINGS.anthropic_api_key, max_tokens=16000,
                         thinking={"type": "adaptive"}, output_config={"effort": SETTINGS.llm_effort},
                         betas=["server-side-fallback-2026-07-01"], model_kwargs={"fallbacks": "default"},
                         timeout=TIMEOUT_SECONDS, max_retries=MAX_RETRIES)


def backup_chat(temperature=0):  # pragma: no cover - needs a key
    """The backup model, or None: LLM_BACKUP_MODEL if set, else the same Groq model on GROQ_API_KEY_2."""
    if SETTINGS.llm_backup_model:
        return _build(SETTINGS.llm_backup_model, temperature=temperature)
    if parse(SETTINGS.llm_model)[0] == "groq" and SETTINGS.groq_api_key_2:
        return _build(SETTINGS.llm_model, SETTINGS.groq_api_key_2, temperature)
    return None


def chat(temperature=0):  # pragma: no cover - needs a key
    primary = _build(SETTINGS.llm_model, temperature=temperature)
    backup = backup_chat(temperature)
    return primary.with_fallbacks([backup]) if backup is not None else primary


def read_json(raw, key, step):
    """The JSON answer in the text of the LLM: the last complete object that has `key`. The LLM may think in words first,
    and those words can hold small JSON pieces (live 29 Dec 2026: a risk entry before the answer stopped the case).
    No such object, for example a cut answer: ValueError, and a person gets the case."""
    found, at, decoder = None, 0, json.JSONDecoder()
    while (at := raw.find("{", at)) >= 0:
        try:
            data, at = decoder.raw_decode(raw, at)
        except json.JSONDecodeError:
            at += 1
            continue
        if key in data:
            found = data
    if found is None:
        raise ValueError(f"{step}: the LLM answer has no JSON object with {key!r}")
    return found


def structured(schema):
    """How the agent loop gets its final structured answer. Claude with thinking on can't be forced to call a
    tool, so it uses the provider's JSON-schema output; Groq keeps the tool strategy."""
    from langchain.agents.structured_output import ProviderStrategy, ToolStrategy
    return ProviderStrategy(schema) if parse(SETTINGS.llm_model)[0] == "anthropic" else ToolStrategy(schema)


def model_id():
    """For the trace: which model answered (mock runs have none)."""
    if SETTINGS.mock:
        return "mock"
    backup = SETTINGS.llm_backup_model or ("backup key" if SETTINGS.groq_api_key_2 else "")
    return SETTINGS.llm_model + (f" (+{backup})" if backup else "")
