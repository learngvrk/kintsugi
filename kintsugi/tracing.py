"""LangSmith tracing: on only when LANGSMITH_TRACING=true and a key is set. LangChain reads the env vars itself."""
from .settings import SETTINGS


def tracing_on() -> bool:
    return SETTINGS.langsmith_tracing and bool(SETTINGS.langsmith_api_key)


def traceable(**kw):
    """langsmith.traceable when installed (a no-op unless tracing is on), else a pass-through."""
    try:
        from langsmith import traceable as _t
        return _t(**kw)
    except ImportError:
        return lambda f: f
