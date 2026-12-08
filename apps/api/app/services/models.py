from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import time
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, Field

from app.core.config import Settings
from app.demo.catalog import replay_content, replay_matches
from app.domain.verification import ModelCall
from app.repositories.verification import VerificationRepository

logger = logging.getLogger(__name__)


class ModelBudgetExceededError(RuntimeError):
    pass


class ProviderUnavailable(RuntimeError):
    pass


class ModelRequest(BaseModel):
    system: str = Field(max_length=8000)
    user: str = Field(max_length=32000)
    schema_version: str = "v1"


class ModelResult(BaseModel):
    provider: str
    model: str
    content: str
    latency_ms: int
    retry_count: int
    used_fallback: bool = False
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


class ModelGateway(Protocol):
    async def complete(
        self, request: ModelRequest, run_id: str | None = None, purpose: str | None = None
    ) -> ModelResult: ...


class ProviderGateway:
    def __init__(
        self,
        settings: Settings,
        verification: VerificationRepository | None = None,
    ) -> None:
        self.settings = settings
        self.verification = verification

    async def complete(
        self,
        request: ModelRequest,
        run_id: str | None = None,
        purpose: str | None = None,
    ) -> ModelResult:
        # Pre-call budget enforcement
        if run_id and self.verification:
            run_doc = await self.verification.database.verification_runs.find_one({"id": run_id})
            if run_doc:
                current_count = run_doc.get("model_call_count", 0)
                if current_count >= self.settings.verification_max_model_calls:
                    raise ModelBudgetExceededError(
                        f"run model call budget exceeded (max {self.settings.verification_max_model_calls})"
                    )

        cached = await self._read_cache(request)
        if cached is not None:
            result = cached
        else:
            result = await self._complete_with_fallback(request, run_id=run_id)
            await self._write_cache(request, result)

        if self.verification:
            # Authoritative accounting in single location
            if run_id:
                inc_dict: dict[str, int] = {"model_call_count": 1}
                if result.prompt_tokens:
                    inc_dict["prompt_tokens"] = result.prompt_tokens
                if result.completion_tokens:
                    inc_dict["completion_tokens"] = result.completion_tokens
                await self.verification.database.verification_runs.update_one(
                    {"id": run_id}, {"$inc": inc_dict}
                )

            await self.verification.create_model_call(
                ModelCall(
                    run_id=run_id,
                    provider=result.provider,
                    model=result.model,
                    purpose=purpose or "OBLIGATION_EXTRACTION",
                    request_schema_version=request.schema_version,
                    response_schema_version="v1",
                    latency_ms=result.latency_ms,
                    prompt_tokens=result.prompt_tokens,
                    completion_tokens=result.completion_tokens,
                    total_tokens=result.total_tokens,
                    retry_count=result.retry_count,
                    used_fallback=result.used_fallback,
                )
            )
        return result

    def _provider_chain(self) -> list[tuple[str, Any, Any, str]]:
        settings = self.settings
        chain: list[tuple[str, Any, Any, str]] = []
        # OpenRouter then AIMLAPI are the intended paid path. Gemini and Groq stay optional.
        if settings.openrouter_api_key and settings.openrouter_primary_model:
            chain.append(
                (
                    "openrouter",
                    settings.openrouter_base_url,
                    settings.openrouter_api_key,
                    settings.openrouter_primary_model,
                )
            )
        if settings.aimlapi_api_key and settings.aimlapi_fallback_model:
            chain.append(
                (
                    "aimlapi",
                    settings.aimlapi_base_url,
                    settings.aimlapi_api_key,
                    settings.aimlapi_fallback_model,
                )
            )
        if settings.gemini_api_key and settings.gemini_model:
            chain.append(("gemini", settings.gemini_base_url, settings.gemini_api_key, settings.gemini_model))
        if settings.groq_api_key and settings.groq_model:
            chain.append(("groq", settings.groq_base_url, settings.groq_api_key, settings.groq_model))
        return chain

    async def _complete_with_fallback(self, request: ModelRequest, run_id: str | None) -> ModelResult:
        providers = self._provider_chain()
        last_error: Exception | None = None
        for index, (provider, base_url, key, model) in enumerate(providers):
            try:
                return await self._attempt(
                    provider,
                    base_url,
                    key,
                    model,
                    request,
                    run_id=run_id,
                    fallback=index > 0,
                )
            except ModelBudgetExceededError:
                raise
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "model_provider_failed provider=%s error_type=%s", provider, type(exc).__name__
                )
        replay = self._demo_replay_result(request)
        if replay is not None:
            logger.info("demo_replay_served reason=%s", "provider_unavailable" if providers else "no_provider")
            return replay
        if not providers:
            raise ProviderUnavailable(
                "No model provider is configured. Set GEMINI_API_KEY, GROQ_API_KEY, or OPENROUTER_API_KEY. "
                "The bundled payments demo still runs when PLANPROOF_DEMO_MODE=true."
            )
        raise ProviderUnavailable(
            "Every configured model provider failed. Check the key, quota, and model name. "
            "The bundled payments demo still runs when PLANPROOF_DEMO_MODE=true."
        ) from last_error

    def _demo_replay_result(self, request: ModelRequest) -> ModelResult | None:
        if not self.settings.planproof_demo_mode or not replay_matches(request.user):
            return None
        return ModelResult(
            provider="demo-replay",
            model="bundled-payments-fixture",
            content=replay_content(),
            latency_ms=0,
            retry_count=0,
            used_fallback=True,
        )

    async def _read_cache(self, request: ModelRequest) -> ModelResult | None:
        if not self.settings.planproof_model_cache or self.verification is None:
            return None
        digest = _prompt_digest(request)
        try:
            hit = await self.verification.database.model_response_cache.find_one({"digest": digest})
        except Exception:
            return None
        if not hit or not hit.get("content") or hit.get("provider") == "demo-replay":
            return None
        return ModelResult(
            provider="cache",
            model=str(hit.get("model") or "cache"),
            content=str(hit["content"]),
            latency_ms=0,
            retry_count=0,
            used_fallback=False,
        )

    async def _write_cache(self, request: ModelRequest, result: ModelResult) -> None:
        if (
            not self.settings.planproof_model_cache
            or self.verification is None
            or result.provider in {"cache", "demo-replay"}
            or not result.content
        ):
            return
        digest = _prompt_digest(request)
        try:
            await self.verification.database.model_response_cache.update_one(
                {"digest": digest},
                {
                    "$set": {
                        "digest": digest,
                        "content": result.content,
                        "provider": result.provider,
                        "model": result.model,
                        "expires_at": datetime.now(UTC) + timedelta(days=7),
                    }
                },
                upsert=True,
            )
        except Exception:
            logger.warning("model_cache_write_failed")

    async def complete_structured(
        self,
        prompt: str,
        schema: type[Any],
        system: str = "",
        run_id: str | None = None,
        purpose: str | None = None,
    ) -> Any:
        sys_prompt = system or "You are a helpful software verification assistant."
        if "json" not in sys_prompt.lower():
            sys_prompt = f"{sys_prompt} Output a valid JSON object."
        schema_json = json.dumps(schema.model_json_schema())
        user_prompt = f"{prompt}\n\nReturn a valid JSON object matching this schema:\n{schema_json}"
        req = ModelRequest(
            system=sys_prompt[:8000],
            user=user_prompt[:32000],
        )
        result = await self.complete(req, run_id=run_id, purpose=purpose)
        data = parse_json_object(result.content)
        return schema.model_validate(data)

    async def _authorize_provider_attempt(self, run_id: str | None) -> None:
        """Check and increment provider attempt budget before each outbound HTTP call."""
        if run_id and self.verification:
            run_doc = await self.verification.database.verification_runs.find_one({"id": run_id})
            if run_doc:
                attempts = run_doc.get("provider_attempts", 0)
                if attempts >= self.settings.planproof_max_provider_attempts_per_run:
                    raise ModelBudgetExceededError(
                        f"run provider attempts budget exceeded (max {self.settings.planproof_max_provider_attempts_per_run})"
                    )
                await self.verification.database.verification_runs.update_one(
                    {"id": run_id}, {"$inc": {"provider_attempts": 1}}
                )

    async def _attempt(
        self,
        provider: str,
        base_url: Any,
        key: Any,
        model: str | None,
        request: ModelRequest,
        run_id: str | None = None,
        fallback: bool = False,
    ) -> ModelResult:
        if not key or not model:
            raise RuntimeError(f"{provider} is not configured")
        started = time.monotonic()
        payload: dict[str, Any] = {
            "model": model,
            "temperature": 0,
            "max_tokens": self.settings.planproof_max_model_output_tokens,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.user},
            ],
        }
        if "json" in request.system.lower() or "json" in request.user.lower():
            payload["response_format"] = {"type": "json_object"}
        for retry in range(2):
            await self._authorize_provider_attempt(run_id)
            try:
                async with httpx.AsyncClient(timeout=self.settings.planproof_model_timeout_seconds) as client:
                    response = await client.post(
                        f"{str(base_url).rstrip('/')}/chat/completions",
                        headers={"Authorization": f"Bearer {key.get_secret_value()}"},
                        json=payload,
                    )
                response.raise_for_status()
                body = response.json()
                usage = body.get("usage", {})
                return ModelResult(
                    provider=provider,
                    model=model,
                    content=body["choices"][0]["message"]["content"],
                    latency_ms=int((time.monotonic() - started) * 1000),
                    retry_count=retry,
                    used_fallback=fallback,
                    prompt_tokens=usage.get("prompt_tokens"),
                    completion_tokens=usage.get("completion_tokens"),
                    total_tokens=usage.get("total_tokens"),
                )
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in {408, 429, 500, 502, 503, 504}:
                    raise
                if retry == 1:
                    raise ProviderUnavailable(provider) from exc
                await asyncio.sleep((0.1 * (2**retry)) + random.uniform(0, 0.05))
            except (httpx.TimeoutException, httpx.TransportError):
                if retry == 1:
                    raise
                await asyncio.sleep((0.1 * (2**retry)) + random.uniform(0, 0.05))
        raise RuntimeError("unreachable")


def _prompt_digest(request: ModelRequest) -> str:
    payload = f"{request.system}\n{request.user}".encode()
    return hashlib.sha256(payload).hexdigest()


def parse_json_object(content: str) -> dict:
    value = json.loads(content)
    if not isinstance(value, dict):
        raise ValueError("model response must be a JSON object")
    return value
