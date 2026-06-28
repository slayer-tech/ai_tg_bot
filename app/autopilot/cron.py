"""Cron-задачи autopilot: golden rule + генерация + batch poll."""

from __future__ import annotations

import logging

from aiogram import Bot
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.ai.deepseek import DeepSeekClient
from app.autopilot.generator import AutopilotGenerator
from app.autopilot.pipeline import run_autopilot_pipeline
from app.autopilot.service import get_or_create_config, should_run_pipeline
from app.billing.subscriptions import ensure_user_billing, is_subscription_active, posts_available
from app.config import Settings
from app.admin_bot.channel_service import is_channel_operational
from app.database.models import AutopilotConfig, Channel, User
from app.database.session import run_with_deadlock_retry
from app.parser.source_fetcher import SourceFetcher
from app.parser.channel_parser import ChannelParser

logger = logging.getLogger(__name__)


class AutopilotCronService:
    def __init__(
        self,
        session_factory: async_sessionmaker,
        settings: Settings,
        bot: Bot,
    ):
        self.session_factory = session_factory
        self.settings = settings
        self.bot = bot
        self.generator = AutopilotGenerator(session_factory, settings, bot)
        self._parser: ChannelParser | None = None
        self._fetcher: SourceFetcher | None = None
        self._deepseek = DeepSeekClient(settings)

    async def _fetcher_ready(self) -> SourceFetcher:
        if self._fetcher is None:
            self._parser = ChannelParser(self.settings)
            self._fetcher = SourceFetcher(self.settings, self._parser)
        return self._fetcher

    async def check_golden_rule(self) -> None:
        async def _run() -> None:
            fetcher = await self._fetcher_ready()
            async with self.session_factory() as session:
                configs = (
                    await session.scalars(
                        select(AutopilotConfig).where(
                            AutopilotConfig.enabled.is_(True),
                            AutopilotConfig.paused.is_(False),
                        )
                    )
                ).all()
                for config in configs:
                    channel = await session.get(Channel, config.channel_id)
                    if not channel or not is_channel_operational(channel):
                        if channel and (config.enabled or not config.paused):
                            config.enabled = False
                            config.paused = True
                        continue
                    owner = await session.get(User, channel.owner_id)
                    if not owner:
                        continue
                    if not await is_subscription_active(session, owner.id):
                        config.paused = True
                        config.enabled = False
                        await self._notify(
                            owner.id,
                            "⏸ <b>Autopilot на паузе</b>\n\nПодписка неактивна или истекла.",
                        )
                        continue
                    counters = await ensure_user_billing(session, owner, self.settings)
                    if posts_available(counters, self.settings) <= 0:
                        config.paused = True
                        await self._notify(owner.id, "⏸ <b>Autopilot на паузе</b>\n\nЛимит постов исчерпан.")
                        continue
                    if not await should_run_pipeline(session, config):
                        continue
                    assigned = await run_autopilot_pipeline(
                        session,
                        channel,
                        settings=self.settings,
                        fetcher=fetcher,
                        deepseek=self._deepseek,
                    )
                    if assigned:
                        logger.info("Autopilot pipeline channel %s: %s candidates", channel.id, assigned)
                await session.commit()

        await run_with_deadlock_retry(_run)

    async def run_generation(self) -> None:
        await self.generator.poll_batches()
        await self.generator.run_once()

    async def _notify(self, user_id: int, text: str) -> None:
        try:
            await self.bot.send_message(user_id, text, parse_mode="HTML")
        except Exception as exc:
            logger.warning("Autopilot notify %s failed: %s", user_id, exc)
