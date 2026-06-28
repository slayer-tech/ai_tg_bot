"""Операции с очередью: выложить сейчас, сдвиг слотов (по спецификации)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.autopilot.slots import build_slot_datetimes
from app.database.models import AutopilotConfig, AutopilotQueueItem, AutopilotQueueStatus, Channel, Draft, DraftStatus


async def shift_queue_after_publish(
    session: AsyncSession,
    channel_id: int,
    *,
    published_item_id: int,
) -> None:
    """Сдвиг на одну позицию назад + пустой слот в конец (без пересчёта jitter)."""
    config = await session.scalar(select(AutopilotConfig).where(AutopilotConfig.channel_id == channel_id))
    if not config:
        return

    active = (
        await session.scalars(
            select(AutopilotQueueItem)
            .where(
                AutopilotQueueItem.channel_id == channel_id,
                AutopilotQueueItem.status.in_(
                    [
                        AutopilotQueueStatus.PENDING.value,
                        AutopilotQueueStatus.GENERATING.value,
                        AutopilotQueueStatus.READY.value,
                    ]
                ),
            )
            .order_by(AutopilotQueueItem.scheduled_at)
        )
    ).all()

    if len(active) < 2:
        return

    slot_times = [it.scheduled_at for it in active]
    remaining = [it for it in active if it.id != published_item_id]
    if not remaining:
        return

    for idx, item in enumerate(remaining):
        if idx >= len(slot_times):
            break
        item.scheduled_at = slot_times[idx]
        if item.draft_id:
            draft = await session.get(Draft, item.draft_id)
            if draft and draft.status == DraftStatus.SCHEDULED.value:
                draft.scheduled_at = slot_times[idx]

    owner_id = remaining[0].owner_id
    last_time = remaining[-1].scheduled_at
    for scheduled_at, layer in build_slot_datetimes(
        config,
        days_ahead=config.generation_days + 5,
        jitter=config.schedule_jitter_enabled,
    ):
        if scheduled_at > last_time:
            session.add(
                AutopilotQueueItem(
                    channel_id=channel_id,
                    owner_id=owner_id,
                    scheduled_at=scheduled_at,
                    generation_layer=layer,
                    status=AutopilotQueueStatus.PENDING.value,
                )
            )
            break


async def publish_ready_item(
    session: AsyncSession,
    item: AutopilotQueueItem,
    channel: Channel,
    *,
    publish_fn,
) -> Draft | None:
    if item.status != AutopilotQueueStatus.READY.value or not item.draft_id:
        return None

    draft = await session.get(Draft, item.draft_id)
    if not draft or draft.status == DraftStatus.PUBLISHED.value:
        return None

    await publish_fn(session, draft, channel.telegram_chat_id)
    published_id = item.id
    item.status = AutopilotQueueStatus.PUBLISHED.value
    item.is_manual = True
    draft.autopilot_queue_id = item.id
    await shift_queue_after_publish(session, channel.id, published_item_id=published_id)
    return draft


async def reschedule_item(
    session: AsyncSession,
    item: AutopilotQueueItem,
    new_scheduled_at,
) -> None:
    item.scheduled_at = new_scheduled_at
    if item.draft_id:
        draft = await session.get(Draft, item.draft_id)
        if draft and draft.status == DraftStatus.SCHEDULED.value:
            draft.scheduled_at = new_scheduled_at
