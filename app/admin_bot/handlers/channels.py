import asyncio
import logging

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from sqlalchemy import select

from app.admin_bot.channel_service import (
    can_disconnect_channel,
    channel_label,
    channel_role_label,
    extract_forward_channel,
    get_active_channel,
    get_channel_member,
    get_user_channels,
    leave_channel_membership,
    link_channel,
    refresh_channel_access,
    set_active_channel,
    unlink_channel,
)
from app.admin_bot.channel_service import channel_label
from app.admin_bot.keyboards import channel_list_kb, connect_flow_kb
from app.admin_bot.keyboards_slim import connect_only_kb
from app.admin_bot.menu import build_main_keyboard, build_main_text
from app.admin_bot.states import OnboardingStates
from app.admin_bot.magic_onboarding import run_magic_onboarding_background
from app.admin_bot.texts import CONNECT_TEXT
from app.admin_bot.ui import reply_callback, reply_message
from app.billing.credits import ReferralService
from app.config import get_settings
from app.database import get_session_factory
from app.database.models import Channel

logger = logging.getLogger(__name__)
router = Router(name="channels")
referrals = ReferralService()
settings = get_settings()


async def _after_channel_linked(
    message_or_callback: Message | CallbackQuery,
    state: FSMContext,
    channel,
) -> None:
    user_id = message_or_callback.from_user.id
    bot = message_or_callback.bot

    factory = get_session_factory()
    async with factory() as session:
        user = await referrals.ensure_user(session, user_id)
        kb, _ = await build_main_keyboard(session, bot, user.id)
        text = await build_main_text(session, bot, user, settings)
        await session.commit()

    extra = (
        f"\n\n✅ Канал <b>{channel_label(channel)}</b> подключён.\n"
        "Нажмите <b>📱 Открыть приложение</b> для настройки и работы с контентом."
    )
    if isinstance(message_or_callback, CallbackQuery):
        await reply_callback(message_or_callback, state, text + extra, reply_markup=kb)
    else:
        await reply_message(message_or_callback, state, text + extra, reply_markup=kb)

    await state.set_state(None)

    if not channel.magic_onboarding_done:
        asyncio.create_task(
            run_magic_onboarding_background(
                get_session_factory(),
                bot,
                user_id=user_id,
                channel_id=channel.id,
                settings=settings,
            )
        )


@router.callback_query(F.data == "channel:connect")
async def on_channel_connect(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(OnboardingStates.waiting_channel_forward)
    await reply_callback(callback, state, CONNECT_TEXT, reply_markup=connect_flow_kb())
    await callback.answer()


@router.callback_query(F.data == "channel:back")
async def on_channel_back(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(None)
    factory = get_session_factory()
    async with factory() as session:
        user = await referrals.ensure_user(session, callback.from_user.id, callback.from_user.username)
        kb, _ = await build_main_keyboard(session, callback.bot, user.id)
        text = await build_main_text(session, callback.bot, user, settings)
        await session.commit()
    await reply_callback(callback, state, text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data == "channel:list")
async def on_channel_list(callback: CallbackQuery, state: FSMContext) -> None:
    factory = get_session_factory()
    async with factory() as session:
        user = await referrals.ensure_user(session, callback.from_user.id)
        channels = await get_user_channels(session, user.id)
        active = await get_active_channel(session, user.id, callback.bot)

        if not channels:
            await session.commit()
            await state.set_state(OnboardingStates.waiting_channel_forward)
            await reply_callback(callback, state, CONNECT_TEXT, reply_markup=connect_flow_kb())
            await callback.answer()
            return

        lines = [
            "📢 <b>Ваши каналы</b>\n",
            "Нажмите, чтобы переключить активный:\n",
            "<i>🛡 админ · 👤 менеджер</i>\n",
        ]
        for ch in channels:
            mark = "✓ " if active and ch.id == active.id else "  "
            status = "🟢" if ch.is_bot_connected else "🔴 нет доступа"
            if ch.owner_id == user.id:
                role = ""
            else:
                member = await get_channel_member(session, ch.id, user.id)
                role = f" ({channel_role_label(ch, user.id, member_role=member.role if member else None)})"
            lines.append(f"{mark}<b>{ch.title or ch.username}</b>{role} {status}")
        await session.commit()

    await reply_callback(
        callback,
        state,
        "\n".join(lines),
        reply_markup=channel_list_kb(channels, active.id if active else None, user.id),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("channel:switch:"))
async def on_channel_switch(callback: CallbackQuery, state: FSMContext) -> None:
    channel_id = int(callback.data.split(":")[-1])
    factory = get_session_factory()
    async with factory() as session:
        user = await referrals.ensure_user(session, callback.from_user.id)
        channel = await set_active_channel(session, user.id, channel_id)
        if channel and callback.bot:
            check = await refresh_channel_access(session, callback.bot, channel)
            if not check.ok:
                await reply_callback(
                    callback,
                    state,
                    f"⚠️ {check.error}\n\nДобавьте бота админом и перешлите пост из канала.",
                    reply_markup=connect_flow_kb(),
                )
                await session.commit()
                await callback.answer()
                return
        kb, _ = await build_main_keyboard(session, callback.bot, user.id)
        text = await build_main_text(session, callback.bot, user, settings)
        await session.commit()

    name = channel_label(channel) if channel else "?"
    await reply_callback(
        callback,
        state,
        f"✅ Активный канал: <b>{name}</b>\n\n{text}",
        reply_markup=kb,
    )
    await callback.answer()


@router.message(OnboardingStates.waiting_channel_forward, F.forward_date)
async def on_channel_forward(message: Message, bot: Bot, state: FSMContext) -> None:
    chat = extract_forward_channel(message)
    if not chat:
        await reply_message(
            message,
            state,
            "❌ Это не пост из канала.\n\nПерешлите любое сообщение из вашего канала.",
            reply_markup=connect_flow_kb(),
        )
        return
    await _link_by_chat_id(message, state, bot, chat.id)


@router.message(OnboardingStates.waiting_channel_forward)
async def on_channel_forward_expected(message: Message, state: FSMContext) -> None:
    await reply_message(
        message,
        state,
        "📎 Перешлите сюда <b>любой пост из канала</b> (не текстом, а именно пересылкой).\n\n"
        "Сначала добавьте бота админом с правами публикации и удаления.",
        reply_markup=connect_flow_kb(),
    )


async def _link_by_chat_id(message: Message, state: FSMContext, bot: Bot, chat_id: int) -> None:
    factory = get_session_factory()
    async with factory() as session:
        user = await referrals.ensure_user(session, message.from_user.id, message.from_user.username)
        channel, err = await link_channel(session, bot, user_id=user.id, chat_id=chat_id)
        await session.commit()

    if err:
        await reply_message(message, state, f"❌ {err}", reply_markup=connect_flow_kb())
        return

    await _after_channel_linked(message, state, channel)


@router.message(Command("channels"))
async def cmd_channels(message: Message, state: FSMContext) -> None:
    factory = get_session_factory()
    async with factory() as session:
        user = await referrals.ensure_user(session, message.from_user.id)
        channels = await get_user_channels(session, user.id)
        active = await get_active_channel(session, user.id, message.bot)
        await session.commit()

    if not channels:
        await state.set_state(OnboardingStates.waiting_channel_forward)
        await reply_message(message, state, CONNECT_TEXT, reply_markup=connect_flow_kb())
        return

    await reply_message(
        message,
        state,
        "📢 Выберите активный канал:",
        reply_markup=channel_list_kb(channels, active.id if active else None, user.id),
    )


@router.callback_query(F.data.startswith("channel:delete:"))
async def on_channel_delete_ask(callback: CallbackQuery, state: FSMContext) -> None:
    channel_id = int(callback.data.split(":")[-1])
    factory = get_session_factory()
    async with factory() as session:
        channel = await session.get(Channel, channel_id)
        if not channel or not can_disconnect_channel(channel, callback.from_user.id):
            await callback.answer("Только владелец может отключить канал", show_alert=True)
            return
        name = channel_label(channel)

    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Да, отключить",
                    callback_data=f"channel:delete_confirm:{channel_id}",
                )
            ],
            [InlineKeyboardButton(text="« Отмена", callback_data="channel:list")],
        ]
    )
    await reply_callback(
        callback,
        state,
        f"🗑 <b>Отключить канал?</b>\n\n<b>{name}</b>\n\n"
        "Бот полностью прекратит работу с этим каналом:\n"
        "autopilot, очередь, запланированные посты и источники будут остановлены.\n"
        "Лимиты по каналу сохранятся (анти-фрод).",
        reply_markup=kb,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("channel:delete_confirm:"))
async def on_channel_delete_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    channel_id = int(callback.data.split(":")[-1])
    factory = get_session_factory()
    async with factory() as session:
        channel = await session.get(Channel, channel_id)
        if not channel or not can_disconnect_channel(channel, callback.from_user.id):
            await callback.answer("Нет доступа", show_alert=True)
            return
        ok = await unlink_channel(session, callback.from_user.id, channel_id)
        user = await referrals.ensure_user(session, callback.from_user.id)
        kb, _ = await build_main_keyboard(session, callback.bot, user.id)
        text = await build_main_text(session, callback.bot, user, settings)
        await session.commit()

    if not ok:
        await callback.answer("Не удалось отключить", show_alert=True)
        return

    await state.set_state(None)
    await reply_callback(callback, state, f"✅ Канал отключён.\n\n{text}", reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("channel:leave:"))
async def on_channel_leave_ask(callback: CallbackQuery, state: FSMContext) -> None:
    channel_id = int(callback.data.split(":")[-1])
    factory = get_session_factory()
    async with factory() as session:
        channel = await session.get(Channel, channel_id)
        if not channel or can_disconnect_channel(channel, callback.from_user.id):
            await callback.answer("Недоступно", show_alert=True)
            return
        member = await get_channel_member(session, channel_id, callback.from_user.id)
        if not member:
            await callback.answer("Вы не в команде этого канала", show_alert=True)
            return
        name = channel_label(channel)

    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Да, выйти",
                    callback_data=f"channel:leave_confirm:{channel_id}",
                )
            ],
            [InlineKeyboardButton(text="« Отмена", callback_data="channel:list")],
        ]
    )
    await reply_callback(
        callback,
        state,
        f"🚪 <b>Выйти из команды канала?</b>\n\n<b>{name}</b>\n\n"
        "Канал останется подключённым. Вы просто перестанете им управлять через бота.",
        reply_markup=kb,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("channel:leave_confirm:"))
async def on_channel_leave_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    channel_id = int(callback.data.split(":")[-1])
    factory = get_session_factory()
    async with factory() as session:
        ok = await leave_channel_membership(
            session, callback.from_user.id, channel_id, settings=settings
        )
        user = await referrals.ensure_user(session, callback.from_user.id)
        kb, _ = await build_main_keyboard(session, callback.bot, user.id)
        text = await build_main_text(session, callback.bot, user, settings)
        await session.commit()

    if not ok:
        await callback.answer("Не удалось выйти", show_alert=True)
        return

    await state.set_state(None)
    await reply_callback(callback, state, f"✅ Вы вышли из команды канала.\n\n{text}", reply_markup=kb)
    await callback.answer()
