"""Token counts of the evals: what each case and each run used, and how many LLM calls failed."""
import json

import pytest

import evals
from kintsugi import usage


def test_mock_evals_report_zero_use(tmp_path):
    df = evals.run_evals(runs=2, db_path=tmp_path / "e.db")
    t = evals.usage_by_run(df)
    assert list(t["run"]) == ["1", "2", "all runs"]
    assert t[[*usage.FIELDS, "tokens_total"]].to_numpy().sum() == 0
    path = evals.save_results("golden", {"usage": t.to_dict(orient="records")}, results_dir=tmp_path)
    assert json.loads(path.read_text())["usage"][-1]["run"] == "all runs"


def test_messages_carry_their_use(tmp_path):
    m = {"id": "T", "customer_id": "C006", "order_id": "O1006", "trigger": "survey", "score": 5, "text": "Great!"}
    assert evals.run_messages([m], db_path=tmp_path / "e.db")[0]["usage"] == dict.fromkeys(usage.FIELDS, 0)


def test_usage_by_run_adds_the_cases_of_each_run():
    pd = evals.pd
    df = pd.DataFrame([{"run": r, "llm_calls": 2, "llm_errors": e, "tokens_in": i, "tokens_out": 5}
                       for r, e, i in ((1, 0, 100), (1, 0, 50), (2, 1, 30))])
    t = evals.usage_by_run(df).set_index("run")
    assert t.loc["1", "tokens_total"] == 160 and t.loc["2", "llm_errors"] == 1
    assert t.loc["all runs", ["llm_calls", "tokens_in", "tokens_out", "tokens_total"]].tolist() == [6, 180, 15, 195]


def _model(answers):
    pytest.importorskip("langchain_core")
    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel

    class Model(GenericFakeChatModel):
        def bind_tools(self, tools, **kw):
            return self
    return Model(messages=iter(answers))


def _answer(tokens_in, tokens_out, **kw):
    from langchain_core.messages import AIMessage
    return AIMessage(kw.pop("content", "ok"), usage_metadata={
        "input_tokens": tokens_in, "output_tokens": tokens_out, "total_tokens": tokens_in + tokens_out}, **kw)


def test_track_counts_only_the_calls_inside_the_block():
    pytest.importorskip("langchain_core")
    model = _model([_answer(10, 1), _answer(20, 2), _answer(40, 4), _answer(80, 8)])
    model.invoke("before")
    with usage.track() as a:
        model.invoke("x")
        model.invoke("y")
    with usage.track() as b:
        model.invoke("z")
    assert a.as_dict() == {"llm_calls": 2, "llm_errors": 0, "tokens_in": 60, "tokens_out": 6}
    assert b.as_dict() == {"llm_calls": 1, "llm_errors": 0, "tokens_in": 80, "tokens_out": 8}


def test_track_counts_the_agent_loop():
    pytest.importorskip("langchain.agents")
    from langchain.agents import create_agent

    def look() -> str:
        """look"""
        return "seen"
    call = {"name": "look", "args": {}, "id": "1"}
    agent = create_agent(_model([_answer(10, 1, content="", tool_calls=[call]), _answer(20, 2)]), [look])
    with usage.track() as used:
        agent.invoke({"messages": [("user", "go")]})
    assert used.as_dict() == {"llm_calls": 2, "llm_errors": 0, "tokens_in": 30, "tokens_out": 3}


def test_a_failed_call_is_counted_as_an_error():
    pytest.importorskip("langchain_core")
    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel

    class NoCredit(GenericFakeChatModel):
        def _generate(self, *a, **kw):
            raise RuntimeError("credit balance is too low")
    with usage.track() as used, pytest.raises(RuntimeError):
        NoCredit(messages=iter([])).invoke("x")
    assert used.as_dict() == {"llm_calls": 1, "llm_errors": 1, "tokens_in": 0, "tokens_out": 0}
