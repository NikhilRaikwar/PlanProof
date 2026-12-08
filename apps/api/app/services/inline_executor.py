"""In-process verification dispatch for hosts that are not Google Cloud Tasks.

The free deployment runs the API and the worker in one process. Cloud Run
request-scoped CPU throttling is a poor fit for this path; use a normal
container (Render free web service) that keeps the process scheduled after
the HTTP response returns.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)

InlineRunner = Callable[[str, int], Awaitable[None]]

_runner: InlineRunner | None = None


def configure_inline_executor(runner: InlineRunner) -> None:
    global _runner
    _runner = runner


def schedule_inline_verification(run_id: str, execution_generation: int) -> bool:
    """Queue a verification run on the current event loop. Returns False if unset."""
    if _runner is None:
        logger.error("inline executor is not configured; run %s was not started", run_id)
        return False
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        logger.error("inline executor requires a running event loop; run %s was not started", run_id)
        return False

    async def _guarded() -> None:
        assert _runner is not None
        try:
            await _runner(run_id, execution_generation)
        except Exception:
            logger.exception("inline verification failed run_id=%s", run_id)

    loop.create_task(_guarded())
    logger.info(
        "inline verification scheduled run_id=%s generation=%s", run_id, execution_generation
    )
    return True
