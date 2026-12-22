"""The one place that builds the chat model (live mode). Every LLM call in Kintsugi goes through chat(), so the
model, the timeout and the retries are set once, and a second provider or key is a change here only."""
from .settings import SETTINGS

TIMEOUT_SECONDS = 30   # a hung call fails the run (the case goes to a human) instead of hanging the app
MAX_RETRIES = 2        # the client retries rate limits and network errors with backoff


def chat(temperature=0):  # pragma: no cover - needs GROQ_API_KEY
    from langchain_groq import ChatGroq
    return ChatGroq(model=SETTINGS.groq_model, api_key=SETTINGS.groq_api_key, temperature=temperature,
                    timeout=TIMEOUT_SECONDS, max_retries=MAX_RETRIES)


def model_id():
    """For the trace: which model answered (mock runs have none)."""
    return "mock" if SETTINGS.mock else f"groq:{SETTINGS.groq_model}"
