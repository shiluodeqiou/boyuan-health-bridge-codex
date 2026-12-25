"""Bounded retries for read-only upstream calls, never database writes."""
import asyncio
import logging
import random
from contextvars import ContextVar
from functools import wraps

import httpx

_log = logging.getLogger(__name__)
_stats = ContextVar("network_retry_stats", default=None)
CONNECT_SECONDS = 5.0


def report_retries(sync):
    @wraps(sync)
    async def run(*args, **kwargs):
        stats = {"retries": 0, "recovered": 0, "exhausted": 0}
        token = _stats.set(stats)
        try:
            result = await sync(*args, **kwargs)
            result["network_retry"] = stats.copy()
            return result
        finally:
            _stats.reset(token)

    return run


async def read_with_retry(operation, *args, **kwargs):
    """Only retry connection establishment timeouts. Keep errors and cancellation intact."""
    stats = _stats.get()
    for attempt in range(3):
        try:
            result = await operation(*args, **kwargs)
        except httpx.ConnectTimeout as exc:
            if attempt == 2:
                if stats is not None:
                    stats["exhausted"] += 1
                exc.retries_exhausted = True
                _log.warning("Upstream ConnectTimeout after 3 attempts")
                raise
            delay = (0.5 * 2**attempt) + random.uniform(0, 0.25)
            _log.warning("Upstream ConnectTimeout: retry %d/2 in %.2fs", attempt + 1, delay)
            await asyncio.sleep(delay)
            if stats is not None:
                stats["retries"] += 1
        else:
            if attempt and stats is not None:
                stats["recovered"] += 1
            return result
