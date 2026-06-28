"""Сервис autopilot: триггер «<= 3 дня», статистика, очередь."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import AutopilotConfig, AutopilotQueueItem, AutopilotQueueStatus, Channel, Draft
from app.scheduler.timing import MSK, now_msk, to_msk


TRIGGER_DAYS_THRESHOLD = 3
MAX_SOURCE_CHANNELS = 5


async def get_or_create_config(session: AsyncSession, channel_id: int) -> AutopilotConfig:
    row = await session.scalar(select(AutopilotConfig).where(AutopilotConfig.channel_id == channel_id))
    if row:
        return row
    row = AutopilotConfig(channel_id=channel_id, weekday_mask=127)
    session.add(row)
    await session.flush()
    return row


def tomorrow_msk() -> date:
    return (now_msk() + timedelta(days=1)).date()


async def count_future_queue_days(session: AsyncSession, channel_id: int) -> int:
    """Уникальные даты в очереди начиная с завтра (pending/generating/ready)."""
    start = datetime.combine(tomorrow_msk(), datetime.min.time(), tzinfo=MSK)
    rows = (
        await session.execute(
            select(AutopilotQueueItem.scheduled_at).where(
                AutopilotQueueItem.channel_id == channel_id,
                AutopilotQueueItem.status.in_(
                    [
                        AutopilotQueueStatus.PENDING.value,
                        AutopilotQueueStatus.GENERATING.value,
                        AutopilotQueueStatus.READY.value,
                    ]
                ),
                AutopilotQueueItem.scheduled_at >= start,
            )
        )
    ).scalars().all()
    days = {to_msk(dt).date() for dt in rows}
    return len(days)


async def should_run_pipeline(session: AsyncSession, config: AutopilotConfig) -> bool:
    if not config.enabled or config.paused:
        return False
    now = datetime.now(timezone.utc)
    if config.first_pipeline_at and config.first_pipeline_at > now:
        return False
    days = await count_future_queue_days(session, config.channel_id)
    return days <= TRIGGER_DAYS_THRESHOLD


async def queue_stats(session: AsyncSession, channel_id: int) -> dict[str, int]:
    counts: dict[str, int] = {}
    for status in AutopilotQueueStatus:
        n = await session.scalar(
            select(func.count())
            .select_from(AutopilotQueueItem)
            .where(AutopilotQueueItem.channel_id == channel_id, AutopilotQueueItem.status == status.value)
        )
        counts[status.value] = int(n or 0)
    return counts


async def next_ready_item(session: AsyncSession, channel_id: int) -> AutopilotQueueItem | None:
    return await session.scalar(
        select(AutopilotQueueItem)
        .where(
            AutopilotQueueItem.channel_id == channel_id,
            AutopilotQueueItem.status == AutopilotQueueStatus.READY.value,
            AutopilotQueueItem.scheduled_at >= now_msk(),
        )
        .order_by(AutopilotQueueItem.scheduled_at)
        .limit(1)
    )


async def mark_queue_published(session: AsyncSession, draft: Draft) -> None:
    if not draft.autopilot_queue_id:
        return
    item = await session.get(AutopilotQueueItem, draft.autopilot_queue_id)
    if item:
        item.status = AutopilotQueueStatus.PUBLISHED.value


async def pause_channel_autopilot(session: AsyncSession, channel: Channel, *, reason: str) -> None:
    config = await get_or_create_config(session, channel.id)
    config.paused = True
    config.enabled = False
