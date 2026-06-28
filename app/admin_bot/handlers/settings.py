import logging
from pathlib import Path

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import func, select

from app.admin_bot.channel_service import get_active_channel
from app.admin_bot.menu import build_main_keyboard
from app.admin_bot.states import SettingsStates
from app.admin_bot.ui import reply_callback, reply_message
from app.database import get_session_factory
from app.database.models import Channel, CompetitorSource
from app.utils.input_formats import (
    SLOTS_CMD_ERROR,
    SLOTS_PROMPT,
    WATERMARK_CMD_ERROR,
    parse_slots_input,
    slots_error_message,
)

logger = logging.getLogger(__name__)
router = Router(name="settings")

WATERMARKS_DIR = Path("uploads/watermarks")


def _settings_kb(channel: Channel | None = None) -> InlineKeyboardMarkup:
    jitter_on = channel.schedule_jitter_enabled if channel else True
    jitter_label = "🎲 Рандом времени: вкл" if jitter_on else "🎲 Рандом времени: выкл"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✨ Похожие каналы", callback_data="settings:competitors")],
            [InlineKeyboardButton(text="✏️ Подпись (Footer)", callback_data="settings:footer")],
            [InlineKeyboardButton(text="🏷 Вотермарка", callback_data="settings:watermark")],
            [InlineKeyboardButton(text=jitter_label, callback_data="settings:jitter")],
            [InlineKeyboardButton(text="« Назад", callback_data="menu:planner")],
        ]
    )


async def build_settings_message(session, user_id: int, bot) -> tuple[str, InlineKeyboardMarkup] | None:
    channel = await get_active_channel(session, user_id, bot)
    if not channel:
        return None

    wm = "не задана"
    slots = "не заданы"
    if channel.watermark_text or channel.watermark_logo_path:
        parts = []
        if channel.watermark_text:
            parts.append(f"текст: {channel.watermark_text}")
        if channel.watermark_logo_path:
            parts.append("логотип ✓")
        wm = ", ".join(parts)
    if channel.smart_timing_slots:
        slots = ", ".join(s["time"] for s in channel.smart_timing_slots if isinstance(s, dict))
        slots += " МСК"
    footer = "не задана"
    if channel.footer_text:
        footer = channel.footer_text[:80] + ("…" if len(channel.footer_text) > 80 else "")

    sources_count = await session.scalar(
        select(func.count())
        .select_from(CompetitorSource)
        .where(CompetitorSource.channel_id == channel.id, CompetitorSource.is_active.is_(True))
    )

    jitter = "вкл (±7–23 мин)" if channel.schedule_jitter_enabled else "выкл"
    text = (
        f"{SETTINGS_TEXT}\n\n"
        f"<b>Текущие значения:</b>\n"
        f"Слоты: <code>{slots}</code>\n"
        f"Рандом времени: <b>{jitter}</b>\n"
        f"Похожие каналы: <b>{sources_count or 0}</b>\n"
        f"Подпись: {footer}\n"
        f"Вотермарка: {wm}"
    )
    return text, _settings_kb(channel)


SETTINGS_TEXT = """⚙️ <b>Настройки канала</b>

<b>Расписание</b> (время по <b>МСК, UTC+3</b>)
<code>/slots 12:00,16:00,19:00</code> — слоты публикаций

<b>Подпись</b>
Кнопка ниже — изменить вручную.

<b>Похожие каналы</b>
Каналы в вашей нише для «Из трендов». Кнопка ниже — добавить или удалить.

<b>Вотермарка</b>
<code>/watermark @channel</code> или кнопка ниже.

<i>Все форматы — в справке → «Форматы ввода».</i>"""


@router.callback_query(F.data == "settings:menu")
async def on_settings_menu(callback: CallbackQuery, state: FSMContext) -> None:
    factory = get_session_factory()
    async with factory() as session:
        rendered = await build_settings_message(session, callback.from_user.id, callback.bot)
        if not rendered:
            kb, _ = await build_main_keyboard(session, callback.bot, callback.from_user.id)
            await session.commit()
            await reply_callback(
                callback,
                state,
                "❌ Сначала подключите канал.",
                reply_markup=kb,
            )
            await callback.answer()
            return
        text, kb = rendered
        await session.commit()

    await reply_callback(callback, state, text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data == "settings:jitter")
async def on_settings_jitter_toggle(callback: CallbackQuery, state: FSMContext) -> None:
    factory = get_session_factory()
    jitter_on = True
    async with factory() as session:
        channel = await get_active_channel(session, callback.from_user.id, callback.bot)
        if not channel:
            await callback.answer("Канал не подключён", show_alert=True)
            return
        channel.schedule_jitter_enabled = not channel.schedule_jitter_enabled
        jitter_on = channel.schedule_jitter_enabled
        rendered = await build_settings_message(session, callback.from_user.id, callback.bot)
        await session.commit()
        if rendered:
            text, kb = rendered
            await reply_callback(callback, state, text, reply_markup=kb)
    state_label = "включена" if jitter_on else "выключена"
    await callback.answer(f"Рандомизация {state_label}")


@router.callback_query(F.data == "settings:footer")
async def on_footer_menu(callback: CallbackQuery, state: FSMContext) -> None:
    factory = get_session_factory()
    async with factory() as session:
        channel = await get_active_channel(session, callback.from_user.id, callback.bot)
        if not channel:
            await callback.answer("Канал не подключён", show_alert=True)
            return
        await state.update_data(channel_id=channel.id, footer_source="settings")
        await session.commit()
    await state.set_state(SettingsStates.footer_edit)
    await reply_callback(
        callback,
        state,
        "✏️ <b>Подпись (Footer)</b>\n\n"
        "Пришлите текст с форматированием.\n"
        "<code>/clear</code> — убрать подпись.",
        reply_markup=_settings_kb(),
    )
    await callback.answer()


@router.callback_query(F.data == "settings:watermark")
async def on_watermark_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(SettingsStates.watermark_upload)
    await reply_callback(
        callback,
        state,
        "🏷 <b>Вотермарка</b>\n\n"
        "Отправьте:\n"
        "• текст — например <code>@mychannel</code>\n"
        "• или PNG/JPG логотип\n\n"
        "Накладывается после ИИ-обработки и на ручные посты при публикации.",
    )
    await callback.answer()


@router.message(SettingsStates.watermark_upload)
async def on_watermark_set(message: Message, state: FSMContext) -> None:
    factory = get_session_factory()
    async with factory() as session:
        channel = await get_active_channel(session, message.from_user.id, message.bot)
        if not channel:
            kb, _ = await build_main_keyboard(session, message.bot, message.from_user.id)
            await reply_message(message, state, "❌ Канал не подключён.", reply_markup=kb)
            await state.clear()
            return

        if message.photo:
            WATERMARKS_DIR.mkdir(parents=True, exist_ok=True)
            file = await message.bot.get_file(message.photo[-1].file_id)
            local = WATERMARKS_DIR / f"ch{channel.id}_{file.file_unique_id}.png"
            await message.bot.download_file(file.file_path, local)
            channel.watermark_logo_path = str(local)
            await session.commit()
            await reply_message(message, state, "✅ Логотип-вотермарка сохранён.", reply_markup=_settings_kb())
        elif message.text:
            channel.watermark_text = message.text.strip()
            await session.commit()
            await reply_message(
                message,
                state,
                f"✅ Текстовая вотермарка: <code>{channel.watermark_text}</code>",
                reply_markup=_settings_kb(),
            )
        else:
            await reply_message(message, state, "Пришлите текст или картинку логотипа.")
            return

    await state.set_state(None)


@router.message(F.text.regexp(r"^/watermark\b"))
async def on_watermark_cmd(message: Message, state: FSMContext) -> None:
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await reply_message(message, state, WATERMARK_CMD_ERROR, reply_markup=_settings_kb())
        return
    text = parts[1].strip()
    factory = get_session_factory()
    async with factory() as session:
        channel = await get_active_channel(session, message.from_user.id, message.bot)
        if not channel:
            await reply_message(message, state, "❌ Канал не подключён.")
            return
        channel.watermark_text = text
        await session.commit()
    await reply_message(message, state, f"✅ Вотермарка: <code>{text}</code>", reply_markup=_settings_kb())


@router.message(F.text.regexp(r"^/slots\b"))
async def on_slots(message: Message, state: FSMContext) -> None:
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await reply_message(message, state, SLOTS_CMD_ERROR, reply_markup=_settings_kb())
        return
    try:
        times = parse_slots_input(parts[1])
    except ValueError as exc:
        await reply_message(message, state, slots_error_message(exc), reply_markup=_settings_kb())
        return
    slots = [{"time": t} for t in times]
    factory = get_session_factory()
    async with factory() as session:
        channel = await get_active_channel(session, message.from_user.id, message.bot)
        if not channel:
            await reply_message(message, state, "❌ Канал не подключён.")
            return
        channel.smart_timing_slots = slots
        await session.commit()
    await reply_message(
        message,
        state,
        f"✅ Слоты (МСК): <code>{', '.join(times)}</code>\n\n"
        f"Парсер подстроится: <b>{len(times)}</b> пост(ов)/день → больше каналов и глубина сканирования.",
        reply_markup=_settings_kb(),
    )
