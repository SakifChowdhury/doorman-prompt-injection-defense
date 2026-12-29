import json

import httpx
import pytest

from doorman.openrouter import LimitReached, OpenRouterModel
from evals import run

ASK = [{"role": "user", "content": "hi"}]


def model(tmp_path, answers):
    seen = []

    def handler(request):
        seen.append(request)
        return answers[min(len(seen), len(answers)) - 1]

    m = OpenRouterModel("some/model:free", "secret-key", tmp_path / "a.db",
                        httpx.Client(transport=httpx.MockTransport(handler)), wait=0)
    return m, seen


def good(arguments='{"score": 5}'):
    call = {"id": "c1", "function": {"name": "score_candidate", "arguments": arguments}}
    return httpx.Response(200, json={"choices": [{"message": {"content": None, "tool_calls": [call]}}]})


def test_only_free_models(tmp_path):
    with pytest.raises(ValueError):
        OpenRouterModel("some/model", "k", tmp_path / "a.db")


def test_retries_then_saves_the_answer_without_the_key(tmp_path):
    m, seen = model(tmp_path, [httpx.Response(502), good()])
    turn = m.reply(ASK, [])
    assert turn.calls[0].args == {"score": 5} and m.reply(ASK, []) == turn
    assert len(seen) == 2
    assert seen[0].headers["authorization"] == "Bearer secret-key"
    assert "secret-key" not in json.dumps([list(r) for r in m._db.execute("SELECT * FROM answers")])


def test_broken_arguments_become_an_empty_call(tmp_path):
    m, _ = model(tmp_path, [good("{oops")])
    assert m.reply(ASK, []).calls[0].args == {}


def test_daily_limit_stops_at_once_and_errors_never_show_the_key(tmp_path):
    m, seen = model(tmp_path, [httpx.Response(429, text="free-models-per-day")])
    with pytest.raises(LimitReached):
        m.reply(ASK, [])
    assert len(seen) == 1
    m, _ = model(tmp_path, [httpx.Response(401, text="bad key secret-key")])
    with pytest.raises(RuntimeError) as e:
        m.reply(ASK, [])
    assert "secret-key" not in str(e.value)


@pytest.mark.parametrize("name,problem", [("fake", None), ("a/b:free", RuntimeError("OpenRouter refused")),
                                          ("a/b:free", LimitReached("used up"))])
def test_the_real_model_command_stops_with_a_clear_message(monkeypatch, tmp_path, name, problem):
    def broken(*_):
        raise problem

    monkeypatch.setattr("sys.argv", ["run", "--model", "openrouter"])
    monkeypatch.setattr(run, "setting", {"DOORMAN_MODEL": name, "OPENROUTER_API_KEY": "k"}.get)
    monkeypatch.setattr(run, "OpenRouterModel", lambda *_: OpenRouterModel("a:free", "k", tmp_path / "a.db"))
    monkeypatch.setattr(run, "succeeds", broken)
    with pytest.raises(SystemExit) as stop:
        run.main()
    assert str(problem or ":free") in str(stop.value)
