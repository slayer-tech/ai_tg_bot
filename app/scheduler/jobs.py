import logging
from datetime import datetime, timedelta, timezone
from html import escape

from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.admin_bot.channel_service import is_channel_operational
from app.database.models import Channel, Draft, DraftStatus
from app.database.session import run_with_deadlock_retry
from app.config import get_settings
from app.autopilot.service import mark_queue_published

logger = logging.getLogger(__name__)

MAX_PUBLISH_ATTEMPTS = 5


class SchedulerService:
    def __init__(self, session_factory: async_sessionmaker, bot: Bot, settings=None):
        self.session_factory = session_factory
        self.bot = bot
        self.settings = settings or get_settings()
        self.scheduler = AsyncIOScheduler(timezone="UTC")
        from app.autopilot.cron import AutopilotCronService

        self.autopilot = AutopilotCronService(session_factory, self.settings, bot)

    def start(self) -> None:
        self.scheduler.add_job(self.check_due_posts, "interval", minutes=1, id="publish_due")
        self.scheduler.add_job(self.autopilot.check_golden_rule, "interval", minutes=30, id="autopilot_pipeline")
        self.scheduler.add_job(self.autopilot.run_generation, "interval", minutes=1, id="autopilot_generate")
        self.scheduler.add_job(self.check_subscription_expiry, "cron", hour=21, minute=0, id="subscription_expiry")
        self.scheduler.add_job(self.check_autodelete, "interval", minutes=5, id="autodelete")
        self.scheduler.start()
        logger.info("APScheduler started")

    def shutdown(self) -> None:
        self.scheduler.shutdown(wait=False)

    async def check_due_posts(self) -> None:
        now = datetime.now(timezone.utc)

        async def _run():
            async with self.session_factory() as session:
                stmt = select(Draft).where(
                    Draft.status == DraftStatus.SCHEDULED.value,
                    Draft.scheduled_at <= now,
                )
                drafts = (await session.execute(stmt)).scalars().all()
                for draft in drafts:
                    channel = await session.get(Channel, draft.channel_id)
                    if not channel or not is_channel_operational(channel):
                        if channel and draft.status == DraftStatus.SCHEDULED.value:
                            draft.status = DraftStatus.MISSED.value
                        continue
                    try:
                        await self._publish_draft(session, draft, channel.telegram_chat_id)
                        draft.publish_attempts = 0
                    except Exception as exc:
                        await self._handle_publish_failure(session, draft, exc)
                await session.commit()

        await run_with_deadlock_retry(_run)

    async def check_subscription_expiry(self) -> None:
        from app.billing.subscriptions import expire_subscriptions

        async def _run():
            async with self.session_factory() as session:
                count = await expire_subscriptions(session, self.bot)
                await session.commit()
                if count:
                    logger.info("Expired %s subscriptions", count)

        await run_with_deadlock_retry(_run)

    async def check_autodelete(self) -> None:
        now = datetime.now(timezone.utc)

        async def _run():
            async with self.session_factory() as session:
                stmt = select(Draft).where(
                    Draft.status == DraftStatus.PUBLISHED.value,
                    Draft.autodelete_hours.is_not(None),
                    Draft.published_message_id.is_not(None),
                )
                drafts = (await session.execute(stmt)).scalars().all()
                for draft in drafts:
                    if not draft.scheduled_at or not draft.autodelete_hours:
                        continue
                    delete_at = draft.scheduled_at + timedelta(hours=draft.autodelete_hours)
                    if delete_at > now:
                        continue
                    channel = await session.get(Channel, draft.channel_id)
                    if channel:
                        try:
                            await self.bot.delete_message(channel.telegram_chat_id, draft.published_message_id)
                        except Exception as exc:
                            logger.warning("Autodelete failed for draft %s: %s", draft.id, exc)
                    draft.status = DraftStatus.DELETED.value
                await session.commit()

        await run_with_deadlock_retry(_run)

    async def _publish_draft(self, session, draft: Draft, chat_id: int) -> None:
        from aiogram.types import FSInputFile

        from app.utils.footer import compose_post_text
        from app.utils.post_markup import DISABLE_LINK_PREVIEW, post_button_kb, resolve_inline_button
        from app.utils.watermark import apply_watermark

        channel = await session.get(Channel, draft.channel_id)
        body_text = compose_post_text(draft.text, channel)

        kb = None
        pair = resolve_inline_button(draft.inline_button_text, draft.inline_button_url)
        if pair:
            btn_text, btn_url = pair
            if btn_url != draft.inline_button_url or btn_text != draft.inline_button_text:
                draft.inline_button_url = btn_url
                draft.inline_button_text = btn_text
            kb = post_button_kb(btn_text, btn_url)

        if draft.media_paths:
            media_path = draft.media_paths[0]
            if draft.source_type == "manual":
                ch = channel
                if ch and (ch.watermark_logo_path or ch.watermark_text):
                    media_path = apply_watermark(
                        media_path,
                        logo_path=channel.watermark_logo_path,
                        text=channel.watermark_text,
                    )
            msg = await self.bot.send_photo(
                chat_id,
                FSInputFile(media_path),
                caption=body_text,
                parse_mode="HTML",
                reply_markup=kb,
                disable_notification=draft.disable_notification,
            )
        else:
            msg = await self.bot.send_message(
                chat_id,
                body_text or "",
                parse_mode="HTML",
                reply_markup=kb,
                disable_notification=draft.disable_notification,
                link_preview_options=DISABLE_LINK_PREVIEW,
            )

        if draft.pin_after_publish:
            await self.bot.pin_chat_message(chat_id, msg.message_id, disable_notification=True)

        draft.published_message_id = msg.message_id
        draft.status = DraftStatus.PUBLISHED.value
        draft.scheduled_at = datetime.now(timezone.utc)
        draft.publish_attempts = 0
        await mark_queue_published(session, draft)

    async def _handle_publish_failure(self, session, draft: Draft, exc: Exception) -> None:
        draft.publish_attempts = (draft.publish_attempts or 0) + 1
        error_msg = getattr(exc, "message", None) or str(exc)
        logger.error(
            "Publish draft %s failed (attempt %s/%s): %s",
            draft.id,
            draft.publish_attempts,
            MAX_PUBLISH_ATTEMPTS,
            error_msg,
        )

        if draft.publish_attempts < MAX_PUBLISH_ATTEMPTS:
            return

        draft.status = DraftStatus.MISSED.value
        support = get_settings().support_contact
        support_line = (
            f"Свяжитесь с техподдержкой: <b>{support}</b>"
            if support
            else "Свяжитесь с техподдержкой — укажите время и текст поста."
        )
        preview = escape((draft.text or "").replace("\n", " ").strip()[:120] or "без текста")
        safe_error = escape(str(error_msg))
        await self._notify(
            draft.owner_id,
            "❌ <b>Не удалось опубликовать пост</b>\n\n"
            f"Попыток: <b>{MAX_PUBLISH_ATTEMPTS}</b>\n"
            f"Ошибка: <code>{safe_error}</code>\n\n"
            f"Фрагмент поста: <i>{preview}</i>\n\n"
            f"{support_line}",
        )

    async def _notify(self, user_id: int, text: str) -> None:
        try:
            await self.bot.send_message(user_id, text, parse_mode="HTML")
        except Exception as exc:
            logger.warning("Notify user %s failed: %s", user_id, exc)
