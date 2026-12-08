import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

from app.api.dependencies import get_mongo
from app.core.errors import DependencyNotReadyError
from app.db.indexes import ensure_indexes
from app.db.mongo import MongoManager

router = APIRouter(prefix="/health", tags=["health"])
logger = logging.getLogger("planproof.health")


class HealthResponse(BaseModel):
    status: str
    mongo: str | None = None
    queue: str | None = None
    execution_mode: str | None = None
    demo_mode: bool | None = None
    model_providers: list[str] | None = None


@router.get("/live", response_model=HealthResponse)
async def live() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get("/ready", response_model=HealthResponse)
async def ready(
    mongo: Annotated[MongoManager, Depends(get_mongo)], request: Request
) -> HealthResponse:
    try:
        await mongo.ping()
        await ensure_indexes(mongo.database())
    except DependencyNotReadyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="required dependency is not configured",
        ) from exc
    except Exception as exc:
        logger.warning("readiness_mongo_unavailable error_type=%s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="required dependency is unavailable",
        ) from exc

    settings = request.app.state.settings
    if not settings.planproof_verification_enabled:
        queue_status = "disabled"
    else:
        queue_status = settings.planproof_execution_mode
    return HealthResponse(
        status="ok",
        mongo="ok",
        queue=queue_status,
        execution_mode=settings.planproof_execution_mode,
        demo_mode=settings.planproof_demo_mode,
        model_providers=settings.configured_model_provider_names(),
    )
