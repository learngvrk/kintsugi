"""Counts what the LLM calls of one block of code used: calls, tokens in and out, failed calls.

    with usage.track() as used:
        agent.run(event_id)
    used.as_dict()   # {"llm_calls": 4, "llm_errors": 0, "tokens_in": 9120, "tokens_out": 1403}

Every LangChain model call inside the block is counted, also those of the agent loop, whatever the provider: the
numbers are the provider's own (AIMessage.usage_metadata). Mock mode makes no LLM calls, so everything stays 0. A
failed call (rate limit, no credit) has no tokens; it is counted in llm_errors, so a run cut short is visible.
"""
import threading
from contextlib import contextmanager
from contextvars import ContextVar

try:
    from langchain_core.callbacks import BaseCallbackHandler
    from langchain_core.tracers.context import register_configure_hook
except ImportError:            # offline install (mock mode only): nothing to count
    BaseCallbackHandler, register_configure_hook = object, None

FIELDS = ("llm_calls", "llm_errors", "tokens_in", "tokens_out")


class Usage(BaseCallbackHandler):
    def __init__(self):
        super().__init__()
        self._lock = threading.Lock()
        self.llm_calls = self.llm_errors = self.tokens_in = self.tokens_out = 0

    def on_llm_end(self, response, **kwargs):
        used = {}
        for generation in (response.generations or [[]])[0][:1]:
            used = getattr(getattr(generation, "message", None), "usage_metadata", None) or {}
        with self._lock:
            self.llm_calls += 1
            self.tokens_in += used.get("input_tokens", 0)
            self.tokens_out += used.get("output_tokens", 0)

    def on_llm_error(self, error, **kwargs):
        with self._lock:
            self.llm_calls += 1
            self.llm_errors += 1

    def as_dict(self):
        return {f: getattr(self, f) for f in FIELDS}


_current = ContextVar("kintsugi_usage", default=None)
if register_configure_hook:    # once per process: LangChain adds the handler in _current to every call
    register_configure_hook(_current, inheritable=True)


@contextmanager
def track():
    used = Usage()
    token = _current.set(used)
    try:
        yield used
    finally:
        _current.reset(token)
