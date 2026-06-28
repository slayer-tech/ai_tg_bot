"""Сборка главного экрана с учётом подключённых каналов."""

from aiogram import Bot
from aiogram.fsm.context import FSMContext
from aiogram.types import InlineKeyboardMarkup

from app.admin_bot.channel_service import (
    channel_label,
    get_active_channel,
    get_connected_channels,
    get_user_channels,
)
from app.admin_bot.keyboards_slim import connect_only_kb, main_menu_kb
from app.admin_bot.texts import CONNECT_TEXT, MENU_TEXT, welcome_text
from app.config import Settings
from app.database.models import Channel, User
from sqlalchemy.ext.asyncio import AsyncSession


async def build_main_keyboard(
    session: AsyncSession,
    bot: Bot,
    user_id: int,
) -> tuple[InlineKeyboardMarkup, Channel | None]:
    connected = await get_connected_channels(session, user_id)
    active = await get_active_channel(session, user_id, bot)
    all_channels = await get_user_channels(session, user_id)

    if not connected:
        return connect_only_kb(), None

    return main_menu_kb(active, all_channels), active


async def build_main_text(
    session: AsyncSession,
    bot: Bot,
    user: User,
    settings: Settings,
    *,
    use_welcome: bool = False,
) -> str:
    active = await get_active_channel(session, user.id, bot)
    connected = await get_connected_channels(session, user.id)

    if not connected:
        return CONNECT_TEXT

    if use_welcome:
        base = welcome_text(
            text_credits=user.text_credits,
            image_credits=user.image_credits,
            unlimited=settings.free_trial_unlimited,
        )
    else:
        base = MENU_TEXT

    return f"{base}\n\n📢 <b>Активный канал:</b> {channel_label(active)}" if active else base
