import pytest

import generator

VALID_OUTPUT = {
    "feature": "x",
    "test_cases": [{"id": "TC-001", "category": "positive", "title": "t", "preconditions": "p",
                    "steps": ["a", "b"], "expected_result": "It works well", "priority": "low"}],
    "regression_risks": ["r"],
}


def test_module_imports_without_api_key(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    # Importing worked (it happened at the top of this file); the key is only needed at call time.
    with pytest.raises(EnvironmentError):
        generator.get_api_key()


def test_get_api_key_returns_key(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "abc")
    assert generator.get_api_key() == "abc"


def test_model_can_be_set_from_environment(monkeypatch):
    import importlib
    monkeypatch.setenv("GROQ_MODEL", "some/other-model")
    importlib.reload(generator)
    assert generator.MODEL == "some/other-model"
    monkeypatch.delenv("GROQ_MODEL")
    importlib.reload(generator)


def test_reasoning_effort_is_sent_for_gpt_oss(monkeypatch):
    import importlib, json
    monkeypatch.setenv("GROQ_API_KEY", "k")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-20b")
    importlib.reload(generator)
    sent = {}

    class Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps({"choices": [{"message": {"content": json.dumps(VALID_OUTPUT)}}]}).encode()

    def fake_urlopen(req):
        sent.update(json.loads(req.data))
        return Resp()

    monkeypatch.setattr(generator.urllib.request, "urlopen", fake_urlopen)
    generator.generate_test_cases("req")
    assert sent["reasoning_effort"] == "low"
    assert sent["max_tokens"] == 6000

    monkeypatch.setenv("GROQ_REASONING_EFFORT", "off")
    sent.clear()
    generator.generate_test_cases("req")
    assert "reasoning_effort" not in sent
    monkeypatch.delenv("GROQ_MODEL"); monkeypatch.delenv("GROQ_REASONING_EFFORT")
    importlib.reload(generator)


def test_retries_when_model_returns_invalid_json(monkeypatch):
    calls = {"n": 0}

    def flaky(_req):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ValueError("Model did not return valid JSON.")
        return {"feature": "ok"}

    monkeypatch.setattr(generator, "_generate_once", flaky)
    assert generator.generate_test_cases("req", attempts=2, pause=0) == {"feature": "ok"}
    assert calls["n"] == 2


def test_gives_up_after_all_attempts_fail(monkeypatch):
    calls = {"n": 0}

    def always_bad(_req):
        calls["n"] += 1
        raise ValueError("Model did not return valid JSON.")

    monkeypatch.setattr(generator, "_generate_once", always_bad)
    with pytest.raises(ValueError):
        generator.generate_test_cases("req", attempts=3, pause=0)
    assert calls["n"] == 3


def test_api_errors_are_not_retried(monkeypatch):
    calls = {"n": 0}

    def unauthorized(_req):
        calls["n"] += 1
        raise RuntimeError("API error 401")

    monkeypatch.setattr(generator, "_generate_once", unauthorized)
    with pytest.raises(RuntimeError):
        generator.generate_test_cases("req", attempts=3, pause=0)
    assert calls["n"] == 1


def test_pause_between_attempts_is_applied(monkeypatch):
    waits = []
    monkeypatch.setattr(generator.time, "sleep", waits.append)
    monkeypatch.setattr(generator, "_generate_once", lambda _r: (_ for _ in ()).throw(ValueError("bad json")))
    with pytest.raises(ValueError):
        generator.generate_test_cases("req", attempts=3, pause=7)
    assert waits == [7, 7]  # between attempts only, not after the last one


def _fake_response(monkeypatch, outputs):
    """Make the API return each of `outputs` in turn as the model's text."""
    import json
    answers = iter(outputs)

    class Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self):
            return json.dumps({"choices": [{"message": {"content": json.dumps(next(answers))}}]}).encode()

    monkeypatch.setenv("GROQ_API_KEY", "k")
    monkeypatch.setattr(generator.urllib.request, "urlopen", lambda req: Resp())


def test_invented_category_is_rejected_and_retried(monkeypatch):
    import copy
    bad = copy.deepcopy(VALID_OUTPUT)
    bad["test_cases"][0]["category"] = "regression_risk"   # the real failure seen in an eval run
    _fake_response(monkeypatch, [bad, VALID_OUTPUT])
    assert generator.generate_test_cases("req", attempts=2, pause=0) == VALID_OUTPUT


def test_output_that_never_validates_raises(monkeypatch):
    import copy
    bad = copy.deepcopy(VALID_OUTPUT)
    bad["test_cases"][0]["category"] = "regression_risk"
    _fake_response(monkeypatch, [bad, bad])
    with pytest.raises(ValueError, match="failed validation: test case 0: bad category"):
        generator.generate_test_cases("req", attempts=2, pause=0)
