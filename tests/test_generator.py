import pytest

import generator


def test_module_imports_without_api_key(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    # Importing worked (it happened at the top of this file); the key is only needed at call time.
    with pytest.raises(EnvironmentError):
        generator.get_api_key()


def test_get_api_key_returns_key(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "abc")
    assert generator.get_api_key() == "abc"
