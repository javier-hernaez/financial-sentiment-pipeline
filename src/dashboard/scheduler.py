"""Unattended runs: the full pipeline for every supported asset, every PIPELINE_SCHEDULE_MINUTES."""

import asyncio
import logging
import time

from ..configs.settings import settings
from .jobs import PipelineBusyError, pipeline_jobs

logger = logging.getLogger(__name__)

TRIGGER = "schedule"


async def run_cycle() -> int:
    """
    Runs the assets one after another, the way the web does. Returns how many runs it started.
    A run already in progress, usually one started from the web, makes it skip the rest of the cycle.
    """
    started = 0
    for index, symbol in enumerate(settings.supported_assets):
        try:
            # The news feeds are shared by all assets, so only the first run downloads them
            await pipeline_jobs.start(
                "full", symbol, settings.schedule_hours, include_social=index == 0, triggered_by=TRIGGER
            )
        except PipelineBusyError:
            logger.info("Scheduled cycle skipped from %s on: another run is in progress", symbol)
            break
        except Exception:
            # The next asset or the next cycle may well work: the loop must outlive any one failure
            logger.exception("Could not start the scheduled run for %s", symbol)
            continue
        started += 1
        await pipeline_jobs.wait()
    return started


async def run_forever(every_minutes: int) -> None:
    """Starts a cycle every `every_minutes`, counted from the start of the previous one."""
    interval = every_minutes * 60
    logger.info("Scheduled runs every %d minutes for %s", every_minutes, ", ".join(settings.supported_assets))
    next_start = time.monotonic() + interval
    while True:
        await asyncio.sleep(max(0.0, next_start - time.monotonic()))
        next_start = time.monotonic() + interval
        try:
            await run_cycle()
        except Exception:
            logger.exception("Scheduled cycle failed")
