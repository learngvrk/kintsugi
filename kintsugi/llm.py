"""The one place that builds the chat model (live mode). Every LLM call in Kintsugi goes through chat(), so the
model, the timeout, the retries and the backup key are set once."""
from .settings import SETTINGS

TIMEOUT_SECONDS = 30   # a hung call fails the run (the case goes to a human) instead of hanging the app
MAX_RETRIES = 2        # the client retries rate limits and network errors with backoff


def _groq(api_key, temperature):  # pragma: no cover - needs a key
    from langchain_groq import ChatGroq
    return ChatGroq(model=SETTINGS.groq_model, api_key=api_key, temperature=temperature,
                    timeout=TIMEOUT_SECONDS, max_retries=MAX_RETRIES)


def chat(temperature=0):  # pragma: no cover - needs GROQ_API_KEY
    """The primary key; if GROQ_API_KEY_2 is set, a call that still fails after its retries (for example the free
    tier's daily cap, HTTP 429) is sent again with the backup key. Same model, so behaviour doesn't change."""
    primary = _groq(SETTINGS.groq_api_key, temperature)
    if not SETTINGS.groq_api_key_2:
        return primary
    return primary.with_fallbacks([_groq(SETTINGS.groq_api_key_2, temperature)])


def model_id():
    """For the trace: which model answered (mock runs have none)."""
    if SETTINGS.mock:
        return "mock"
    return f"groq:{SETTINGS.groq_model}" + (" (+backup key)" if SETTINGS.groq_api_key_2 else "")


def chat_with_tools(tools, temperature=0):  # pragma: no cover - needs GROQ_API_KEY
    """The agent loop's model: tools bound on the primary and on the backup key."""
    primary = _groq(SETTINGS.groq_api_key, temperature).bind_tools(tools)
    if not SETTINGS.groq_api_key_2:
        return primary
    return primary.with_fallbacks([_groq(SETTINGS.groq_api_key_2, temperature).bind_tools(tools)])
