"""Уведомления владельцу о новых постах autopilot."""

from __future__ import annotations

import logging
from html import escape

from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.database.models import Channel, Draft
from app.scheduler.timing import format_schedule_msk

logger = logging.getLogger(__name__)


def new_post_notify_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📋 Очередь", callback_data="autopilot:queue"),
                InlineKeyboardButton(text="📅 Календарь", callback_data="calendar:week"),
            ],
        ]
    )


async def notify_autopilot_draft_ready(
    bot: Bot,
    owner_id: int,
    channel: Channel,
    draft: Draft,
) -> None:
    ch_name = escape(channel.title or channel.username or str(channel.id))
    when = format_schedule_msk(draft.scheduled_at) if draft.scheduled_at else "скоро"
    preview = escape((draft.text or "").replace("\n", " ")[:120])
    text = (
        "📝 <b>Новый пост в очереди Autopilot</b>\n\n"
        f"📢 Канал: <b>{ch_name}</b>\n"
        f"🕒 Публикация: <b>{when}</b>\n\n"
        f"<i>{preview}…</i>\n\n"
        "Проверьте в календаре или очереди — при необходимости отредактируйте до выхода."
    )
    try:
        await bot.send_message(
            owner_id,
            text,
            parse_mode="HTML",
            reply_markup=new_post_notify_kb(),
        )
    except Exception as exc:
        logger.warning("Autopilot notify owner %s failed: %s", owner_id, exc)
