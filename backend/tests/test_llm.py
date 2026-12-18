import json

import httpx
import pytest

from backend.app import llm
from backend.app.config import Settings


def install_provider(monkeypatch, handler):
    original_client = httpx.AsyncClient
    settings = Settings(llm_provider="groq", llm_api_key="fixture-key", _env_file=None)
    monkeypatch.setattr(llm, "get_settings", lambda: settings)
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **kwargs: original_client(
        transport=httpx.MockTransport(handler), **kwargs
    ))


def test_groq_rank_redacts_and_uses_structured_output(monkeypatch):
    import asyncio

    def response(request):
        assert str(request.url) == "https://api.groq.com/openai/v1/chat/completions"
        body = json.loads(request.content)
        assert body["model"] == "openai/gpt-oss-120b"
        assert body["response_format"]["json_schema"]["strict"] is True
        assert "private@example.test" not in request.content.decode()
        assert "raw-logs-must-stay-local" not in request.content.decode()
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({
            "hypotheses": [
                {"cause": "redis_memory_pressure", "confidence": 50},
                {"cause": "db_pool_exhaustion", "confidence": 80},
            ]
        })}}]})

    install_provider(monkeypatch, response)
    result = asyncio.run(llm.rank_hypotheses("payment-api", "Timeout for private@example.test",
                                              "raw-logs-must-stay-local"))
    assert result[0]["cause"] == "db_pool_exhaustion"


@pytest.mark.parametrize("status", [200, 429, 503])
def test_bad_provider_result_retries_and_falls_back(monkeypatch, status):
    import asyncio

    attempts = 0

    def response(_):
        nonlocal attempts
        attempts += 1
        return httpx.Response(status, json={"choices": [{"message": {"content": '{"hypotheses":[{"cause":"bad","confidence":900}]}'}}]})

    install_provider(monkeypatch, response)
    assert asyncio.run(llm.rank_hypotheses("svc", "timeout", "")) is None
    assert attempts == 2


def test_disabled_provider_does_not_connect(monkeypatch):
    import asyncio

    monkeypatch.setattr(llm, "get_settings", lambda: Settings(
        llm_provider="disabled", groq_api_key="existing-but-disabled", _env_file=None
    ))
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **_: pytest.fail("unexpected network request"))
    assert asyncio.run(llm.rank_hypotheses("svc", "timeout", "")) is None
