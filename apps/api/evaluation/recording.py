"""Model gateway for evaluations.

Replay mode never calls a provider. Obligation extraction is a pure function of
the claim sentences in the prompt (see evaluation.claims). Investigation and
revision prompts receive fixed empty JSON so the graph can finish. Live mode
calls ProviderGateway and stores the response under a seed-scoped cache key.
A cache miss in live mode is a failed live call, not a silent replay.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from app.services.models import ModelGateway, ModelRequest, ModelResult, ProviderUnavailable
from evaluation.claims import extraction_json

REPLAY_PROVIDER = "deterministic-replay"
EXTRACTOR_NAME = "claim-block-v1"


class RecordingGateway:
    def __init__(
        self,
        *,
        mode: str,
        seed: int,
        inner: ModelGateway | None = None,
        cache_path: Path | None = None,
    ) -> None:
        if mode not in {"replay", "live"}:
            raise ValueError("mode must be replay or live")
        self.mode = mode
        self.seed = seed
        self.inner = inner
        self.cache_path = cache_path
        self.calls = 0
        self._cache = _load_cache(cache_path)

    async def complete(
        self,
        request: ModelRequest,
        run_id: str | None = None,
        purpose: str | None = None,
    ) -> ModelResult:
        del run_id
        self.calls += 1
        if self.mode == "live":
            return await self._live(request, purpose)
        return ModelResult(
            provider=REPLAY_PROVIDER,
            model=f"{EXTRACTOR_NAME}-seed-{self.seed}",
            content=replay_content(request, purpose),
            latency_ms=0,
            retry_count=0,
            used_fallback=False,
        )

    async def complete_structured(
        self,
        prompt: str,
        schema: type,
        system: str = "",
        run_id: str | None = None,
        purpose: str | None = None,
    ):
        from app.services.models import parse_json_object

        request = ModelRequest(
            system=(system or "Return JSON.")[:8000],
            user=f"{prompt}\n\nReturn a valid JSON object."[:32000],
        )
        result = await self.complete(request, run_id=run_id, purpose=purpose)
        return schema.model_validate(parse_json_object(result.content))

    async def _live(self, request: ModelRequest, purpose: str | None) -> ModelResult:
        if self.inner is None:
            raise ProviderUnavailable(
                "Live eval mode needs a configured model provider. Replay mode does not."
            )
        key = cache_key(self.seed, request)
        cached = self._cache.get(key)
        if cached is not None:
            return ModelResult.model_validate(cached)
        result = await self.inner.complete(request, purpose=purpose)
        payload = result.model_dump(mode="json")
        self._cache[key] = payload
        if self.cache_path is not None:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            with self.cache_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({"key": key, "result": payload}, sort_keys=True) + "\n")
        return result


def cache_key(seed: int, request: ModelRequest) -> str:
    payload = f"{seed}\n{request.system}\n{request.user}".encode()
    return hashlib.sha256(payload).hexdigest()


def replay_content(request: ModelRequest, purpose: str | None) -> str:
    system = request.system.lower()
    if purpose == "INVESTIGATION_PLANNING" or "investigation planning" in system:
        return '{"intents":[]}'
    if purpose == "PLAN_REVISION" or "updated implementation plan" in system:
        return json.dumps(
            {
                "executive_summary": "Deterministic replay does not author a revised plan.",
                "implementation_plan": [],
                "plan_changes": [],
            },
            sort_keys=True,
        )
    if purpose == "OBLIGATION_EXTRACTION" or "formal obligation extractor" in system:
        return extraction_json(request.user)
    return "{}"


def _load_cache(path: Path | None) -> dict[str, dict]:
    if path is None or not path.is_file():
        return {}
    loaded: dict[str, dict] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        loaded[row["key"]] = row["result"]
    return loaded
