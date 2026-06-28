"""Round-robin генерация: layer 0 sync API, layer 1+ Batch API."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from aiogram import Bot
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.admin_bot.channel_service import is_channel_operational
from app.ai.batch_rewriter import AnthropicBatchRewriter, task_status_from_batch
from app.ai.image import ImageGenerator
from app.ai.rewriter import PostRewriter, aspect_from_format
from app.ai.text import TextGenerator
from app.ai.vision import VisionAnalyzer
from app.billing.subscriptions import consume_image, consume_post, is_subscription_active
from app.config import Settings
from app.database.models import (
    AutopilotConfig,
    AutopilotQueueItem,
    AutopilotQueueStatus,
    AutopilotTask,
    AutopilotTaskStatus,
    Channel,
    Draft,
    DraftStatus,
    User,
)
from app.autopilot.notify import notify_autopilot_draft_ready
from app.database.session import run_with_deadlock_retry

logger = logging.getLogger(__name__)

LAYER0_INTERVAL_SEC = 5
BATCH_INTERVAL_SEC = 2
ERROR_PAUSE_SEC = 60
MAX_FAILS = 3


class AutopilotGenerator:
    def __init__(self, session_factory: async_sessionmaker, settings: Settings, bot: Bot | None = None):
        self.session_factory = session_factory
        self.settings = settings
        self._bot = bot
        self._paused_until: datetime | None = None
        self._resume_item_id: int | None = None
        self._last_request_by_channel: dict[int, datetime] = {}
        self._text_gen = TextGenerator(settings)
        self._rewriter = PostRewriter(self._text_gen)
        self._batch = AnthropicBatchRewriter(settings)
        self._vision = VisionAnalyzer(settings)
        self._image_gen = ImageGenerator(settings, Path("uploads/generated"))

    async def run_once(self) -> None:
        if self._paused_until and datetime.now(timezone.utc) < self._paused_until:
            return
        try:
            await run_with_deadlock_retry(self._process_round_robin)
        except Exception as exc:
            logger.error("Autopilot generator failed: %s", exc)
            self._pause()

    async def poll_batches(self) -> None:
        async with self.session_factory() as session:
            tasks = (
                await session.scalars(
                    select(AutopilotTask).where(
                        AutopilotTask.status.in_(
                            [
                                AutopilotTaskStatus.SUBMITTED.value,
                                AutopilotTaskStatus.PROCESSING.value,
                            ]
                        ),
                        AutopilotTask.batch_id.is_not(None),
                    )
                )
            ).all()
            batch_ids = {t.batch_id for t in tasks if t.batch_id}

        for batch_id in batch_ids:
            status, results = await self._batch.poll_batch(batch_id)
            if status != "ended":
                continue
            async with self.session_factory() as session:
                for result in results:
                    task = await session.scalar(
                        select(AutopilotTask).where(AutopilotTask.custom_id == result.custom_id)
                    )
                    if not task:
                        continue
                    item = await session.get(AutopilotQueueItem, task.queue_item_id)
                    if not item:
                        continue
                    channel = await session.get(Channel, item.channel_id)
                    owner = await session.get(User, item.owner_id)
                    if not result.ok or not result.rewritten_text or not channel or not owner:
                        item.status = AutopilotQueueStatus.FAILED.value
                        task.status = AutopilotTaskStatus.FAILED.value
                        task.error_message = result.error
                        continue
                    config = await session.scalar(
                        select(AutopilotConfig).where(AutopilotConfig.channel_id == channel.id)
                    )
                    if not config or not config.enabled or config.paused:
                        item.status = AutopilotQueueStatus.PENDING.value
                        task.status = AutopilotTaskStatus.FAILED.value
                        continue
                    if not await is_subscription_active(session, owner.id):
                        item.status = AutopilotQueueStatus.PENDING.value
                        continue
                    if not await consume_post(session, owner.id, self.settings):
                        item.status = AutopilotQueueStatus.PENDING.value
                        continue
                    draft = Draft(
                        channel_id=channel.id,
                        owner_id=owner.id,
                        status=DraftStatus.SCHEDULED.value,
                        source_type="autopilot",
                        text=result.rewritten_text,
                        media_paths=list(item.media_paths or []),
                        image_prompt=result.image_prompt,
                        scheduled_at=item.scheduled_at,
                        autopilot_queue_id=item.id,
                    )
                    session.add(draft)
                    await session.flush()
                    item.draft_id = draft.id
                    item.status = AutopilotQueueStatus.READY.value
                    task.status = AutopilotTaskStatus.COMPLETED.value
                    task.completed_at = datetime.now(timezone.utc)
                    if self._bot:
                        await notify_autopilot_draft_ready(self._bot, owner.id, channel, draft)
                await session.commit()

    def _pause(self) -> None:
        self._paused_until = datetime.now(timezone.utc) + timedelta(seconds=ERROR_PAUSE_SEC)

    async def _rate_limit(self, channel_id: int, layer: int) -> None:
        interval = LAYER0_INTERVAL_SEC if layer == 0 else BATCH_INTERVAL_SEC
        last = self._last_request_by_channel.get(channel_id)
        if last is None:
            return
        elapsed = (datetime.now(timezone.utc) - last).total_seconds()
        if elapsed < interval:
            await asyncio.sleep(interval - elapsed)

    async def _process_round_robin(self) -> None:
        async with self.session_factory() as session:
            configs = list(
                (
                    await session.scalars(
                        select(AutopilotConfig).where(
                            AutopilotConfig.enabled.is_(True),
                            AutopilotConfig.paused.is_(False),
                        )
                    )
                ).all()
            )
            if not configs:
                return
            channel_ids = [c.channel_id for c in configs]
            max_layer = await session.scalar(
                select(AutopilotQueueItem.generation_layer)
                .where(
                    AutopilotQueueItem.channel_id.in_(channel_ids),
                    AutopilotQueueItem.status == AutopilotQueueStatus.PENDING.value,
                    AutopilotQueueItem.source_text.is_not(None),
                    AutopilotQueueItem.draft_id.is_(None),
                )
                .order_by(AutopilotQueueItem.generation_layer.desc())
                .limit(1)
            )
            if max_layer is None:
                return

        if self._resume_item_id:
            ok = await self._generate_one(self._resume_item_id)
            if not ok:
                return
            self._resume_item_id = None

        for layer in range(max_layer + 1):
            for config in configs:
                items = await self._pending_items(config.channel_id, layer)
                for item in items:
                    ok = await self._generate_one(item.id)
                    if not ok:
                        self._resume_item_id = item.id
                        return

    async def _pending_items(self, channel_id: int, layer: int) -> list[AutopilotQueueItem]:
        async with self.session_factory() as session:
            return list(
                (
                    await session.scalars(
                        select(AutopilotQueueItem)
                        .where(
                            AutopilotQueueItem.channel_id == channel_id,
                            AutopilotQueueItem.generation_layer == layer,
                            AutopilotQueueItem.status == AutopilotQueueStatus.PENDING.value,
                            AutopilotQueueItem.source_text.is_not(None),
                            AutopilotQueueItem.draft_id.is_(None),
                        )
                        .order_by(AutopilotQueueItem.scheduled_at)
                    )
                ).all()
            )

    async def _generate_one(self, item_id: int) -> bool:
        async with self.session_factory() as session:
            item = await session.get(AutopilotQueueItem, item_id)
            if not item or item.status != AutopilotQueueStatus.PENDING.value:
                return True
            channel = await session.get(Channel, item.channel_id)
            owner = await session.get(User, item.owner_id)
            if not channel or not owner:
                item.status = AutopilotQueueStatus.FAILED.value
                await session.commit()
                return True
            if not is_channel_operational(channel):
                item.status = AutopilotQueueStatus.FAILED.value
                await session.commit()
                return True
            cfg = await session.scalar(
                select(AutopilotConfig).where(AutopilotConfig.channel_id == channel.id)
            )
            if not cfg or not cfg.enabled or cfg.paused:
                return True
            if not await is_subscription_active(session, owner.id):
                cfg = await session.scalar(
                    select(AutopilotConfig).where(AutopilotConfig.channel_id == channel.id)
                )
                if cfg:
                    cfg.paused = True
                await session.commit()
                return True

            layer = item.generation_layer
            if layer >= 1 and self.settings.anthropic_api_key:
                if await self._submit_batch(session, item, channel):
                    return True

            item.status = AutopilotQueueStatus.GENERATING.value
            await session.commit()

        await self._rate_limit(item.channel_id, layer)

        try:
            async with self.session_factory() as session:
                item = await session.get(AutopilotQueueItem, item_id)
                channel = await session.get(Channel, item.channel_id)
                owner = await session.get(User, item.owner_id)
                if not item or not channel or not owner:
                    return True
                cfg = await session.scalar(
                    select(AutopilotConfig).where(AutopilotConfig.channel_id == channel.id)
                )
                if not cfg or not cfg.enabled or cfg.paused:
                    item.status = AutopilotQueueStatus.PENDING.value
                    await session.commit()
                    return True

                image_path = None
                if item.media_paths and item.media_type in {"photo", "album"}:
                    image_path = item.media_paths[0]

                rewrite = await self._rewriter.rewrite(
                    item.source_text or "",
                    channel,
                    image_path=image_path,
                    media_type=item.media_type,
                )
                self._last_request_by_channel[item.channel_id] = datetime.now(timezone.utc)

                if rewrite.skipped or not rewrite.rewritten_text:
                    item.status = AutopilotQueueStatus.FAILED.value
                    await session.commit()
                    return True

                media_paths = await self._build_media(channel, item, rewrite)
                if media_paths and not await consume_image(session, owner.id, self.settings):
                    logger.warning("Image limit exhausted for owner %s", owner.id)

                if not await consume_post(session, owner.id, self.settings):
                    item.status = AutopilotQueueStatus.PENDING.value
                    cfg = await session.scalar(
                        select(AutopilotConfig).where(AutopilotConfig.channel_id == channel.id)
                    )
                    if cfg:
                        cfg.paused = True
                    await session.commit()
                    return True

                draft = Draft(
                    channel_id=channel.id,
                    owner_id=owner.id,
                    status=DraftStatus.SCHEDULED.value,
                    source_type="autopilot",
                    text=rewrite.rewritten_text,
                    media_paths=media_paths,
                    image_prompt=rewrite.image_prompt,
                    scheduled_at=item.scheduled_at,
                    autopilot_queue_id=item.id,
                )
                session.add(draft)
                await session.flush()
                item.draft_id = draft.id
                item.status = AutopilotQueueStatus.READY.value
                item.fail_count = 0
                await session.commit()
                if self._bot and channel and owner:
                    await notify_autopilot_draft_ready(self._bot, owner.id, channel, draft)
                return True

        except Exception as exc:
            logger.error("Generate item %s failed: %s", item_id, exc)
            async with self.session_factory() as session:
                item = await session.get(AutopilotQueueItem, item_id)
                if not item:
                    return False
                item.fail_count = (item.fail_count or 0) + 1
                if item.fail_count >= MAX_FAILS:
                    item.status = AutopilotQueueStatus.FAILED.value
                    await session.commit()
                    return True
                item.status = AutopilotQueueStatus.PENDING.value
                await session.commit()
            self._pause()
            return False

    async def _submit_batch(
        self, session, item: AutopilotQueueItem, channel: Channel
    ) -> bool:
        custom_id = f"aq-{item.id}-{uuid.uuid4().hex[:8]}"
        req = self._batch.build_request(
            custom_id=custom_id,
            channel=channel,
            original_text=item.source_text or "",
            media_type=item.media_type,
        )
        await self._rate_limit(item.channel_id, item.generation_layer)
        batch_id = await self._batch.submit_batch([req])
        self._last_request_by_channel[item.channel_id] = datetime.now(timezone.utc)
        if not batch_id:
            return False

        item.status = AutopilotQueueStatus.GENERATING.value
        item.anthropic_batch_id = batch_id
        session.add(
            AutopilotTask(
                queue_item_id=item.id,
                channel_id=channel.id,
                batch_id=batch_id,
                custom_id=custom_id,
                status=AutopilotTaskStatus.SUBMITTED.value,
            )
        )
        await session.commit()
        return True

    async def _build_media(self, channel: Channel, item: AutopilotQueueItem, rewrite) -> list[str]:
        paths = list(item.media_paths or [])
        if not paths or item.media_type not in {"photo", "album", "video"}:
            return paths
        source_image = paths[0]
        if source_image.startswith("http"):
            if rewrite.image_prompt:
                try:
                    path = await self._image_gen.generate(
                        rewrite.image_prompt,
                        aspect=aspect_from_format(rewrite.image_format),
                    )
                    if channel.watermark_logo_path or channel.watermark_text:
                        from app.utils.watermark import apply_watermark

                        path = apply_watermark(
                            path,
                            logo_path=channel.watermark_logo_path,
                            text=channel.watermark_text,
                        )
                    return [path]
                except Exception as exc:
                    logger.warning("Autopilot image generate from URL failed: %s", exc)
            return []
        if rewrite.image_prompt:
            try:
                path = await self._image_gen.generate(
                    rewrite.image_prompt,
                    aspect=aspect_from_format(rewrite.image_format),
                )
                if channel.watermark_logo_path or channel.watermark_text:
                    from app.utils.watermark import apply_watermark

                    path = apply_watermark(
                        path,
                        logo_path=channel.watermark_logo_path,
                        text=channel.watermark_text,
                    )
                return [path]
            except Exception as exc:
                logger.warning("Autopilot image generate failed: %s", exc)
        if item.media_type in {"photo", "album"}:
            edit_context = rewrite.image_prompt or await self._vision.describe_for_edit(source_image)
            unique_path = await self._image_gen.uniqueify_image(
                source_image,
                context=edit_context or "",
                watermark_logo=channel.watermark_logo_path,
                watermark_text=channel.watermark_text,
            )
            return [unique_path]
        return paths
