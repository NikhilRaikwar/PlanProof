from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.api.workflow import dispatch_verification_run
from app.core.config import Settings
from app.main import create_app
from app.services.inline_executor import schedule_inline_verification


def test_production_inline_demo_boots_without_gcp_or_github() -> None:
    settings = Settings(
        planproof_env="production",
        planproof_execution_mode="inline",
        planproof_demo_mode=True,
        mongodb_uri=SecretStr("mongodb://example:27017"),
        session_secret=SecretStr("dummy-session-secret-32-chars-long!"),
    )
    assert settings.planproof_execution_mode == "inline"
    assert settings.github_app_is_configured is False
    assert create_app(settings) is not None


def test_production_cloud_tasks_still_requires_gcp() -> None:
    with pytest.raises(ValidationError, match="PLANPROOF_GCP_PROJECT_ID"):
        Settings(
            planproof_env="production",
            planproof_execution_mode="cloud_tasks",
            mongodb_uri=SecretStr("mongodb://example:27017"),
            session_secret=SecretStr("dummy-session-secret-32-chars-long!"),
            github_app_id="123",
            github_app_private_key=SecretStr("key"),
        )


def test_demo_routes_fail_closed_when_disabled_and_publish_the_brief() -> None:
    app = create_app(Settings(mongodb_uri=None, planproof_demo_mode=False))
    with TestClient(app) as client:
        denied = client.post("/v1/auth/demo")
        brief = client.get("/v1/demo/brief")
    assert denied.status_code == 404
    assert denied.json()["detail"] == "demo mode is disabled"
    assert brief.status_code == 200
    assert "services/payment.py" in brief.json()["candidate_plan"]
    assert brief.json()["replay"] is True


def test_demo_session_requires_a_signing_secret() -> None:
    app = create_app(Settings(mongodb_uri=None, planproof_demo_mode=True))
    with TestClient(app) as client:
        response = client.post("/v1/auth/demo")
    assert response.status_code == 503
    assert "SESSION_SECRET" in response.json()["detail"]


def test_readiness_reports_inline_mode() -> None:
    settings = Settings(
        mongodb_uri=SecretStr("mongodb://example:27017"),
        planproof_execution_mode="inline",
        planproof_demo_mode=True,
    )
    app = create_app(settings)

    class Mongo:
        async def ping(self) -> None:
            return None

        def database(self):
            collection = MagicMock()
            collection.create_indexes = AsyncMock()
            collection.drop_index = AsyncMock()
            database = MagicMock()
            database.repository_snapshots = collection
            database.verification_runs = collection
            database.get_collection.return_value = collection
            return database

    app.state.mongo = Mongo()
    with TestClient(app) as client:
        response = client.get("/health/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["queue"] == "inline"
    assert body["execution_mode"] == "inline"
    assert body["demo_mode"] is True
    assert body["model_providers"] == []


@pytest.mark.asyncio
async def test_inline_dispatch_does_not_call_cloud_tasks(monkeypatch) -> None:
    scheduled: list[tuple[str, int]] = []

    def _schedule(run_id: str, generation: int) -> bool:
        scheduled.append((run_id, generation))
        return True

    monkeypatch.setattr("app.services.inline_executor.schedule_inline_verification", _schedule)

    async def _boom(*_args, **_kwargs):
        raise AssertionError("cloud tasks should not run in inline mode")

    monkeypatch.setattr("app.services.cloud_tasks.CloudTasksDispatcher.dispatch_run", _boom)
    database = MagicMock()
    database.verification_runs.find_one_and_update = AsyncMock(
        return_value={"id": "run-1", "execution_generation": 2}
    )
    database.verification_runs.update_one = AsyncMock()
    settings = Settings(planproof_execution_mode="inline")
    assert await dispatch_verification_run("run-1", database, settings) is True
    assert scheduled == [("run-1", 2)]
    database.verification_runs.update_one.assert_awaited()


def test_schedule_without_a_runner_returns_false() -> None:
    import app.services.inline_executor as executor

    previous = executor._runner
    executor._runner = None
    try:
        assert schedule_inline_verification("run-x", 0) is False
    finally:
        executor._runner = previous
