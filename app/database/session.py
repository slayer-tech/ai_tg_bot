import asyncio
import logging
from collections.abc import AsyncGenerator, Callable, Coroutine
from typing import Any, TypeVar

from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

T = TypeVar("T")

DEADLOCK_CODES = {"40P01", "40001"}
MAX_RETRIES = 5
BASE_DELAY = 0.1


def _is_deadlock(exc: BaseException) -> bool:
    if isinstance(exc, DBAPIError) and exc.orig is not None:
        code = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
        return code in DEADLOCK_CODES
    return False


async def run_with_deadlock_retry(
    fn: Callable[[], Coroutine[Any, Any, T]],
    *,
    max_retries: int = MAX_RETRIES,
) -> T:
    """Retry transaction on PostgreSQL deadlock (40P01) or serialization failure (40001)."""
    delay = BASE_DELAY
    for attempt in range(max_retries):
        try:
            return await fn()
        except (OperationalError, DBAPIError) as exc:
            if not _is_deadlock(exc) or attempt == max_retries - 1:
                raise
            logger.warning("Deadlock detected, retry %s/%s", attempt + 1, max_retries)
            await asyncio.sleep(delay)
            delay *= 2
    raise RuntimeError("unreachable")


class DatabaseSession:
    """Context manager wrapping session + deadlock-safe commit."""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def commit(self) -> None:
        await run_with_deadlock_retry(self._commit)

    async def _commit(self) -> None:
        await self.session.commit()

    async def rollback(self) -> None:
        await self.session.rollback()


async def session_scope(factory) -> AsyncGenerator[DatabaseSession, None]:
    async with factory() as session:
        db = DatabaseSession(session)
        try:
            yield db
            await db.commit()
        except Exception:
            await db.rollback()
            raise
