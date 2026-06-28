import logging

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select

from app.admin_bot.handlers.settings import _settings_kb
from app.admin_bot.channel_service import get_active_channel
from app.admin_bot.channel_service import get_usable_channel, is_channel_operational
from app.admin_bot.keyboards import competitors_kb, magic_report_kb
from app.admin_bot.sources_ui import (
    SOURCES_DISCOVER_EMPTY,
    SOURCES_HINT,
    SOURCES_HINT_EMPTY,
    competitors_back_mode,
)
from app.admin_bot.states import OnboardingStates, SettingsStates
from app.admin_bot.ui import reply_callback, reply_message
from app.config import get_settings
from app.database import get_session_factory
from app.database.models import Channel, CompetitorSource
from app.parser.discovery import discover_competitors
from app.ai.text import TextGenerator
from app.utils.footer import entities_from_message, message_to_html
from app.utils.input_formats import SLOTS_PROMPT, parse_slots_input, slots_error_message

logger = logging.getLogger(__name__)
router = Router(name="magic")
settings = get_settings()
text_gen = TextGenerator(settings)


@router.callback_query(F.data.startswith("magic:footer:"))
async def on_magic_edit_footer(callback: CallbackQuery, state: FSMContext) -> None:
    channel_id = int(callback.data.split(":")[-1])
    await state.update_data(channel_id=channel_id, footer_source="magic")
    await state.set_state(SettingsStates.footer_edit)
    await reply_callback(
        callback,
        state,
        "✏️ <b>Новая подпись (Footer)</b>\n\n"
        "Пришлите текст с форматированием (жирный, курсив, ссылки).\n"
        "Отправьте <code>/clear</code>, чтобы убрать подпись.",
    )
    await callback.answer()


@router.message(SettingsStates.footer_edit)
async def on_footer_saved(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    channel_id = data.get("channel_id")
    if not channel_id:
        await state.clear()
        return

    factory = get_session_factory()
    async with factory() as session:
        channel = await get_usable_channel(session, channel_id, message.from_user.id)
        if not channel:
            await reply_message(message, state, "❌ Канал отключён или недоступен.")
            await state.clear()
            return

        kb = magic_report_kb(channel_id) if data.get("footer_source") == "magic" else _settings_kb()

        if (message.text or "").strip() == "/clear":
            channel.footer_text = None
            channel.footer_entities = None
            await session.commit()
            await reply_message(message, state, "✅ Подпись удалена.", reply_markup=kb)
        else:
            channel.footer_text = message_to_html(message)
            channel.footer_entities = entities_from_message(message)
            await session.commit()
            await reply_message(
                message,
                state,
                f"✅ Подпись сохранена:\n\n{channel.footer_text}",
                reply_markup=kb,
            )

    await state.set_state(None)


@router.callback_query(F.data.startswith("magic:slots:"))
async def on_magic_edit_slots(callback: CallbackQuery, state: FSMContext) -> None:
    channel_id = int(callback.data.split(":")[-1])
    await state.update_data(channel_id=channel_id, slots_source="magic")
    await state.set_state(SettingsStates.timing_slots)
    await reply_callback(
        callback,
        state,
        SLOTS_PROMPT,
    )
    await callback.answer()


@router.message(SettingsStates.timing_slots)
async def on_magic_slots_saved(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    channel_id = data.get("channel_id")
    try:
        times = parse_slots_input(message.text or "")
    except ValueError as exc:
        await reply_message(message, state, slots_error_message(exc))
        return

    factory = get_session_factory()
    async with factory() as session:
        channel = await get_usable_channel(session, channel_id, message.from_user.id)
        if not channel:
            await reply_message(message, state, "❌ Канал отключён или недоступен.")
            await state.clear()
            return
        channel.smart_timing_slots = [{"time": t} for t in times]
        await session.commit()

    await state.set_state(None)
    kb = magic_report_kb(channel_id) if data.get("slots_source") == "magic" else _settings_kb()
    await reply_message(
        message,
        state,
        f"✅ Слоты обновлены (МСК): <code>{', '.join(times)}</code>",
        reply_markup=kb,
    )


async def _load_source_usernames(session, channel_id: int) -> list[str]:
    return list(
        (
            await session.execute(
                select(CompetitorSource.source_username).where(
                    CompetitorSource.channel_id == channel_id,
                    CompetitorSource.is_active.is_(True),
                )
            )
        ).scalars().all()
    )


async def _show_sources_screen(
    callback: CallbackQuery,
    state: FSMContext,
    channel_id: int,
    usernames: list[str],
    *,
    source: str,
) -> None:
    await state.set_state(OnboardingStates.reviewing_competitors)
    await state.update_data(channel_id=channel_id, competitors_source=source)
    hint = SOURCES_HINT_EMPTY if not usernames else SOURCES_HINT
    await reply_callback(
        callback,
        state,
        hint,
        reply_markup=competitors_kb(usernames, channel_id, back=competitors_back_mode(source)),
    )


async def _open_competitors_screen(
    callback: CallbackQuery,
    state: FSMContext,
    channel_id: int,
    *,
    source: str = "settings",
) -> None:
    factory = get_session_factory()
    async with factory() as session:
        channel = await get_usable_channel(session, channel_id, callback.from_user.id)
        if not channel:
            await callback.answer("Канал отключён или недоступен", show_alert=True)
            return
        usernames = await _load_source_usernames(session, channel_id)
        await session.commit()

    await _show_sources_screen(callback, state, channel_id, usernames, source=source)
    await callback.answer()


@router.callback_query(F.data.startswith("sources:discover:"))
async def on_sources_discover(callback: CallbackQuery, state: FSMContext) -> None:
    channel_id = int(callback.data.split(":")[-1])
    data = await state.get_data()
    source = data.get("competitors_source", "settings")

    factory = get_session_factory()
    async with factory() as session:
        channel = await get_usable_channel(session, channel_id, callback.from_user.id)
        if not channel:
            await callback.answer("Канал отключён или недоступен", show_alert=True)
            return

        description = (channel.description or channel.writing_style or "").strip()
        usernames = await _load_source_usernames(session, channel_id)
        if not description:
            await reply_callback(
                callback,
                state,
                "❌ Не знаю тематику канала.\n\n"
                "Опишите канал при подключении или добавьте каналы вручную через ➕.",
                reply_markup=competitors_kb(usernames, channel_id, back=competitors_back_mode(source)),
            )
            await callback.answer()
            return

        await callback.answer("Ищу…")
        suggestions = await discover_competitors(description, text_gen, bot=callback.bot)

        for username in suggestions:
            if username in usernames:
                continue
            if len(usernames) >= 10:
                break
            session.add(CompetitorSource(channel_id=channel_id, source_username=username))
            usernames.append(username)

        await session.commit()

    if not suggestions:
        await reply_callback(
            callback,
            state,
            SOURCES_DISCOVER_EMPTY,
            reply_markup=competitors_kb(usernames, channel_id, back=competitors_back_mode(source)),
        )
        return

    await _show_sources_screen(callback, state, channel_id, usernames, source=source)


@router.callback_query(F.data == "autopilot:competitors")
async def on_autopilot_competitors(callback: CallbackQuery, state: FSMContext) -> None:
    factory = get_session_factory()
    async with factory() as session:
        channel = await get_active_channel(session, callback.from_user.id, callback.bot)
        await session.commit()
    if not channel:
        await callback.answer("Сначала подключите канал", show_alert=True)
        return
    await _open_competitors_screen(callback, state, channel.id, source="autopilot")


@router.callback_query(F.data == "settings:competitors")
async def on_settings_competitors(callback: CallbackQuery, state: FSMContext) -> None:
    factory = get_session_factory()
    async with factory() as session:
        channel = await get_active_channel(session, callback.from_user.id, callback.bot)
        await session.commit()
    if not channel:
        await callback.answer("Сначала подключите канал", show_alert=True)
        return
    await _open_competitors_screen(callback, state, channel.id, source="settings")


@router.callback_query(F.data.startswith("magic:competitors:"))
async def on_magic_competitors(callback: CallbackQuery, state: FSMContext) -> None:
    channel_id = int(callback.data.split(":")[-1])
    await _open_competitors_screen(callback, state, channel_id, source="magic")
