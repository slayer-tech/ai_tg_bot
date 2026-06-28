import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")


async def retry_with_backoff(
    fn: Callable[[], Awaitable[T]],
    *,
    max_attempts: int = 5,
    base_delay: float = 300.0,
    on_retry: Callable[[int, Exception], Awaitable[None]] | None = None,
) -> T:
    """Retry failed API calls. Default delay 5 minutes per TZ."""
    delay = base_delay
    last_exc: Exception | None = None

    for attempt in range(1, max_attempts + 1):
        try:
            return await fn()
        except Exception as exc:
            last_exc = exc
            if attempt >= max_attempts:
                break
            logger.warning("Operation failed (attempt %s/%s): %s", attempt, max_attempts, exc)
            if on_retry:
                await on_retry(attempt, exc)
            await asyncio.sleep(delay)

    assert last_exc is not None
    raise last_exc
