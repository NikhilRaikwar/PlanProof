from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.demo.catalog import DEMO_CANDIDATE_PLAN, DEMO_CHANGE_REQUEST
from app.services.models import (
    ModelRequest,
    ProviderGateway,
    ProviderUnavailable,
    parse_json_object,
)


class FakeResponse:
    def __init__(self, status=200, content='{"ok":true}'):
        self.status_code, self._content = status, content
        self.request = httpx.Request("POST", "https://provider.test")
        self.headers = {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                "provider error",
                request=self.request,
                response=httpx.Response(self.status_code, request=self.request),
            )

    def json(self):
        return {
            "choices": [{"message": {"content": self._content}}],
            "usage": {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5},
        }


class FakeClient:
    responses = []

    def __init__(self, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def post(self, *args, **kwargs):
        value = self.responses.pop(0)
        if isinstance(value, Exception):
            raise value
        return value


def settings() -> Settings:
    return Settings(
        openrouter_api_key=SecretStr("primary"),
        openrouter_primary_model="primary-model",
        aimlapi_api_key=SecretStr("fallback"),
        aimlapi_fallback_model="fallback-model",
    )


@pytest.mark.asyncio
async def test_primary_success_records_usage(monkeypatch) -> None:
    FakeClient.responses = [FakeResponse()]
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    result = await ProviderGateway(settings()).complete(ModelRequest(system="s", user="u"))
    assert (result.provider, result.model, result.total_tokens, result.used_fallback) == (
        "openrouter",
        "primary-model",
        5,
        False,
    )


@pytest.mark.asyncio
async def test_transient_primary_retries_then_succeeds(monkeypatch) -> None:
    FakeClient.responses = [httpx.ConnectError("offline"), FakeResponse()]
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr("app.services.models.asyncio.sleep", AsyncMock())
    result = await ProviderGateway(settings()).complete(ModelRequest(system="s", user="u"))
    assert result.retry_count == 1 and not result.used_fallback


@pytest.mark.asyncio
async def test_primary_exhaustion_uses_fallback(monkeypatch) -> None:
    FakeClient.responses = [
        httpx.ReadTimeout("timeout"),
        httpx.ReadTimeout("timeout"),
        FakeResponse(),
    ]
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr("app.services.models.asyncio.sleep", AsyncMock())
    result = await ProviderGateway(settings()).complete(ModelRequest(system="s", user="u"))
    assert result.provider == "aimlapi" and result.used_fallback


@pytest.mark.asyncio
async def test_both_providers_fail(monkeypatch) -> None:
    FakeClient.responses = [httpx.ConnectError("x") for _ in range(4)]
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr("app.services.models.asyncio.sleep", AsyncMock())
    with pytest.raises(ProviderUnavailable, match="Every configured model provider failed"):
        await ProviderGateway(settings()).complete(ModelRequest(system="s", user="u"))


@pytest.mark.asyncio
async def test_missing_provider_keys_fail_with_a_clear_error() -> None:
    gateway = ProviderGateway(Settings())
    with pytest.raises(ProviderUnavailable, match="No model provider is configured"):
        await gateway.complete(ModelRequest(system="s", user="a plan that is not the demo"))


@pytest.mark.asyncio
async def test_demo_replay_covers_the_bundled_plan_when_keys_are_missing() -> None:
    gateway = ProviderGateway(Settings(planproof_demo_mode=True))
    result = await gateway.complete(
        ModelRequest(
            system="extract",
            user=f"Change request:\n{DEMO_CHANGE_REQUEST}\nCandidate plan:\n{DEMO_CANDIDATE_PLAN}",
        )
    )
    assert result.provider == "demo-replay"
    assert "obligations" in result.content


@pytest.mark.asyncio
async def test_demo_replay_is_the_fallback_when_configured_providers_fail(monkeypatch) -> None:
    FakeClient.responses = [httpx.ConnectError("quota")] * 4
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr("app.services.models.asyncio.sleep", AsyncMock())
    gateway = ProviderGateway(
        Settings(
            planproof_demo_mode=True,
            openrouter_api_key=SecretStr("primary"),
            openrouter_primary_model="primary-model",
            aimlapi_api_key=SecretStr("fallback"),
            aimlapi_fallback_model="fallback-model",
        )
    )
    result = await gateway.complete(
        ModelRequest(system="extract", user=f"{DEMO_CANDIDATE_PLAN}\npartial refund")
    )
    assert result.provider == "demo-replay"


@pytest.mark.asyncio
async def test_provider_chain_can_put_anthropic_first(monkeypatch) -> None:
    seen: list[str] = []

    class AnthropicResponse(FakeResponse):
        def json(self):
            return {
                "content": [{"type": "text", "text": "{\"ok\": true}"}],
                "usage": {"input_tokens": 2, "output_tokens": 3},
            }

    class RecordingClient(FakeClient):
        async def post(self, url, *args, **kwargs):
            del args, kwargs
            seen.append(url)
            return AnthropicResponse()

    monkeypatch.setattr(httpx, "AsyncClient", RecordingClient)
    gateway = ProviderGateway(
        Settings(
            _env_file=None,
            planproof_provider_chain="anthropic,openai",
            anthropic_api_key=SecretStr("anthropic-key"),
            anthropic_model="claude-test",
            openai_api_key=SecretStr("openai-key"),
            openai_model="gpt-test",
        )
    )
    result = await gateway.complete(ModelRequest(system="s", user="u"))
    assert result.provider == "anthropic"
    assert result.total_tokens == 5
    assert seen and seen[0].endswith("/v1/messages")


def test_structured_response_rejects_invalid_json_and_non_object() -> None:
    with pytest.raises(ValueError):
        parse_json_object("not-json")
    with pytest.raises(ValueError):
        parse_json_object("[]")
