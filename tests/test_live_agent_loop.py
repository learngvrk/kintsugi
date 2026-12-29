"""The live agent loop (LangChain create_agent) run offline with a scripted fake chat model: checks the wiring
(read tools, structured plan, budget, giving up) without calling Groq. Skipped when LangChain isn't installed."""
from types import SimpleNamespace

import pytest

pytest.importorskip("langchain.agents")
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402

from kintsugi import agent_behind as ab, database as db, llm  # noqa: E402
from tests.conftest import make_customer  # noqa: E402


class _Fake(GenericFakeChatModel):
    def bind_tools(self, tools, **kw):
        return self


def _call(name, i, **args):
    return AIMessage("", tool_calls=[{"name": name, "args": args, "id": f"c{i}"}])


def _loop(monkeypatch, replies, cid="C001"):
    monkeypatch.setattr(llm, "chat", lambda temperature=0: _Fake(messages=iter(replies)))
    monkeypatch.setattr(llm, "backup_chat", lambda temperature=0: None)
    cust = make_customer(cid)
    run = SimpleNamespace(order=None, cust=cust, signals={"sentiment": "negative"},
                          ctx={"requests": [{"id": "Q1", "kind": "extra_charge", "order_id": "",
                                         "quote": "Refund the extra charge", "withdrawn": False}]})
    rt = ab.ReadTools(cust, db.account_of(cid))
    return ab._live_loop(run, rt, "I was charged twice. Refund the extra charge."), rt


def test_the_agent_reads_with_its_tools_and_ends_with_a_structured_plan(monkeypatch):
    plan = {"summary": "second charge on O1007", "requests": [{"id": "Q1", "kind": "extra_charge", "order_id": "O1007",
                                                                     "reason_code": "duplicate_charge"}],
            "actions": [
        {"kind": "refund", "order_id": "O1007", "reason_code": "duplicate_charge", "reason": "second charge",
         "evidence": "charged twice"}]}
    out, rt = _loop(monkeypatch, [_call("list_orders", 1), _call("payments", 2, order_id="O1007"),
                                  _call("submit_plan", 3, **plan)])
    assert out.status == "plan" and [s[0] for s in out.steps] == ["list_orders", "payments"]
    assert out.plan["actions"][0]["reason_code"] == "duplicate_charge"
    assert out.plan["requests"][0]["id"] == "Q1" and out.plan["requests"][0]["order_id"] == "O1007"
    assert any("PAY-O1007-2" in seen for seen in rt.seen)      # evidence can be checked against what it saw


def test_a_text_answer_means_the_agent_gave_up(monkeypatch):
    out, _ = _loop(monkeypatch, [_call("list_orders", 1), AIMessage("They should get a refund.")])
    assert out.status == "gave_up" and "text" in out.reason


def test_the_tool_call_budget_stops_an_agent_that_never_submits(monkeypatch):
    out, _ = _loop(monkeypatch, [_call("list_orders", i) for i in range(1, 30)])
    assert out.status == "gave_up" and len(out.steps) <= ab.MAX_TOOL_CALLS and "budget" in out.reason


def test_the_time_budget_stops_the_agent_before_another_model_call(monkeypatch):
    monkeypatch.setattr(ab, "MAX_SECONDS", -1)
    out, _ = _loop(monkeypatch, [_call("list_orders", 1), _call("list_orders", 2)])
    assert out.status == "gave_up" and out.steps == [] and "budget" in out.reason
