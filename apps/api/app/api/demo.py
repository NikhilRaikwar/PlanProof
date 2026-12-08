"""Guest demo session for the bundled payments fixture.

Enabled only when PLANPROOF_DEMO_MODE=true. Each visitor gets a separate
account id so demo projects stay isolated. This does not install the GitHub App.
"""

from __future__ import annotations

import hashlib
import os
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse

from app.api.dependencies import get_mongo, get_settings_dep, sign_cookie_value
from app.core.config import Settings
from app.db.mongo import MongoManager
from app.demo.catalog import DEMO_CANDIDATE_PLAN, DEMO_CHANGE_REQUEST, DEMO_FIXTURE_ID
from app.domain.projects import Project, RepositorySourceType
from app.domain.runs import RepositorySnapshot
from app.ingestion.service import INDEX_VERSION, PARSER_VERSION, SnapshotIngestionService
from app.ingestion.sources import seeded_fixture_source
from app.repositories.projects import ProjectsRepository
from app.repositories.runs import RunRepository
from app.services.quotas import QuotaService

router = APIRouter(prefix="/v1", tags=["demo"])
_SESSION_COOKIE = "__session"


def _resolve_fixtures_root() -> Path:
    env_root = os.environ.get("PLANPROOF_FIXTURES_ROOT")
    if env_root and Path(env_root).exists():
        return Path(env_root)
    current = Path(__file__).resolve()
    for parent in current.parents:
        candidate = parent / "demo-repos"
        if candidate.exists() and candidate.is_dir():
            return candidate
    return Path("/demo-repos")


def require_demo_mode(settings: Annotated[Settings, Depends(get_settings_dep)]) -> Settings:
    """Fail before Mongo dependencies run, so a disabled demo does not need a database."""
    if not settings.planproof_demo_mode:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "demo mode is disabled")
    if settings.session_secret is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "SESSION_SECRET is not set. The demo cannot sign a session until it is configured.",
        )
    return settings


def _client_key(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    host = forwarded.split(",", 1)[0].strip()
    if host:
        return host
    return request.client.host if request.client else "unknown"


@router.get("/demo/brief")
async def demo_brief() -> dict:
    """Public description of the bundled demo. Contains no secrets and no eval scores."""
    return {
        "fixture_id": DEMO_FIXTURE_ID,
        "change_request": DEMO_CHANGE_REQUEST,
        "candidate_plan": DEMO_CANDIDATE_PLAN,
        "replay": True,
        "note": (
            "When no model key is configured, or every configured provider fails, "
            "this exact plan replays a recorded claim list. Repository tools still "
            "run against the bundled fixture. This is not an evaluation score."
        ),
    }


def _demo_mongo(
    request: Request,
    _settings: Annotated[Settings, Depends(require_demo_mode)],
) -> MongoManager:
    return get_mongo(request)


def _demo_quota(
    mongo: Annotated[MongoManager, Depends(_demo_mongo)],
    settings: Annotated[Settings, Depends(require_demo_mode)],
) -> QuotaService:
    return QuotaService(mongo.database(), settings)


@router.post("/auth/demo")
async def start_demo(
    request: Request,
    mongo: Annotated[MongoManager, Depends(_demo_mongo)],
    settings: Annotated[Settings, Depends(require_demo_mode)],
    quota_service: Annotated[QuotaService, Depends(_demo_quota)],
):
    limiter = getattr(request.app.state, "rate_limiter", None)
    if limiter is not None and not limiter.is_allowed(
        f"demo:{_client_key(request)}", max_requests=8, window_seconds=600
    ):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "demo session rate limit exceeded",
            headers={"Retry-After": "600"},
        )

    login = f"demo-{secrets.token_hex(4)}"
    installation_id = secrets.randbelow(800_000_000) + 100_000_000
    now = datetime.now(UTC)
    token = secrets.token_urlsafe(32)
    await mongo.database().github_sessions.insert_one(
        {
            "token_hash": hashlib.sha256(token.encode()).hexdigest(),
            "installation_id": installation_id,
            "account_login": login,
            "demo": True,
            "created_at": now,
            "expires_at": now + timedelta(days=1),
        }
    )

    account_key = str(installation_id)
    await quota_service.reserve_snapshot_quota(account_key, login)
    project = Project(
        name="Partial Refund Demo",
        owner_id=login,
        repository_source_type=RepositorySourceType.SEEDED,
        fixture_id=DEMO_FIXTURE_ID,
        data_scope="DEMO",
    )
    await ProjectsRepository(mongo).create(project)
    source = seeded_fixture_source(DEMO_FIXTURE_ID, _resolve_fixtures_root())
    records = RunRepository(mongo)
    snapshot = RepositorySnapshot(
        project_id=project.id,
        repository_identity=source.identity,
        source_type=source.source_type,
        requested_ref=source.requested_ref,
        parser_version=PARSER_VERSION,
        index_version=INDEX_VERSION,
    )
    await records.create_snapshot(snapshot)
    await quota_service.acquire_active_ingestion_reservation(login, snapshot.id)
    try:
        ready = await SnapshotIngestionService(records, settings=settings).ingest(snapshot.id, source)
    finally:
        await quota_service.release_active_reservation(snapshot.id)

    signed = sign_cookie_value(token, settings)
    payload = {
        "connected": True,
        "account_login": login,
        "installation_id": installation_id,
        "session_token": signed,
        "demo": True,
        "project_id": project.id,
        "snapshot_id": ready.id,
        "change_request": DEMO_CHANGE_REQUEST,
        "candidate_plan": DEMO_CANDIDATE_PLAN,
    }
    response = JSONResponse(payload)
    response.set_cookie(
        _SESSION_COOKIE,
        signed,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="none" if settings.session_cookie_secure else "lax",
        max_age=24 * 60 * 60,
        path="/",
    )
    return response
