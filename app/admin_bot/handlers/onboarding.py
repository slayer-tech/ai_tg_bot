import logging
from pathlib import Path

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select

from app.admin_bot.keyboards import competitors_kb, magic_report_kb
from app.admin_bot.menu import build_main_keyboard, build_main_text
from app.admin_bot.setup_wizard import (
    WATERMARKS_DIR,
    format_setup_complete,
    go_to_competitors_step,
    go_to_footer_step,
    go_to_jitter_step,
    go_to_slots_step,
    go_to_watermark_step,
    is_skip,
)
from app.admin_bot.sources_ui import SOURCES_HINT_UPDATED, competitors_back_mode
from app.admin_bot.states import OnboardingStates
from app.admin_bot.ui import reply_callback, reply_message
from app.ai.text import TextGenerator
from app.billing.credits import ReferralService
from app.config import get_settings
from app.database import get_session_factory
from app.database.models import Channel, CompetitorSource
from app.parser.discovery import discover_competitors, normalize_channel_username, validate_channel_username
from app.utils.footer import entities_from_message, message_to_html
from app.utils.input_formats import parse_slots_input, slots_error_message

logger = logging.getLogger(__name__)
router = Router(name="onboarding")
referrals = ReferralService()
settings = get_settings()
text_gen = TextGenerator(settings)


async def _channel_id_from_state(state: FSMContext) -> int | None:
    data = await state.get_data()
    return data.get("channel_id")


@router.message(OnboardingStates.setup_description)
@router.message(OnboardingStates.waiting_description)
async def on_setup_description(message: Message, state: FSMContext) -> None:
    channel_id = await _channel_id_from_state(state)
    description = (message.text or "").strip()
    if not channel_id or len(description) < 10:
        await reply_message(
            message,
            state,
            "❌ Опишите канал чуть подробнее (минимум 10 символов).\n\n"
            "Например: <i>Канал про маркетинг для малого бизнеса. Короткие практичные посты.</i>",
        )
        return

    await reply_message(message, state, "⏳ Ищу похожие каналы в вашей нише…")

    factory = get_session_factory()
    async with factory() as session:
        channel = await session.get(Channel, channel_id)
        if not channel:
            await reply_message(message, state, "Канал не найден. Подключите канал снова.")
            await state.clear()
            return
        channel.description = description

        suggestions = await discover_competitors(description, text_gen, bot=message.bot, limit=5)
        added = 0
        for username in suggestions[:5]:
            exists = await session.scalar(
                select(CompetitorSource).where(
                    CompetitorSource.channel_id == channel_id,
                    CompetitorSource.source_username == username,
                )
            )
            if not exists:
                session.add(CompetitorSource(channel_id=channel_id, source_username=username))
                added += 1

        await session.commit()

    if added:
        hint = (
            f"🔎 Нашли <b>{added}</b> похожих каналов — они уже в списке источников.\n"
            "Проверите и дополните на шаге 6."
        )
    elif suggestions:
        hint = "🔎 Похожие каналы уже были в списке — проверите на шаге 6."
    else:
        hint = (
            "😕 <b>Не смогли найти похожие каналы</b> по описанию.\n"
            "Добавьте источники сами на шаге 6 (кнопка ➕)."
        )

    await reply_message(message, state, hint)
    await go_to_watermark_step(message, state)


@router.message(OnboardingStates.setup_watermark)
async def on_setup_watermark(message: Message, state: FSMContext) -> None:
    channel_id = await _channel_id_from_state(state)
    if not channel_id:
        await state.clear()
        return

    if is_skip(message.text):
        await go_to_footer_step(message, state)
        return

    factory = get_session_factory()
    async with factory() as session:
        channel = await session.get(Channel, channel_id)
        if not channel:
            await reply_message(message, state, "Канал не найден.")
            await state.clear()
            return

        if message.photo:
            WATERMARKS_DIR.mkdir(parents=True, exist_ok=True)
            file = await message.bot.get_file(message.photo[-1].file_id)
            local = WATERMARKS_DIR / f"ch{channel.id}_{file.file_unique_id}.png"
            await message.bot.download_file(file.file_path, local)
            channel.watermark_logo_path = str(local)
            channel.watermark_text = None
            await session.commit()
        elif message.text and message.text.strip():
            channel.watermark_text = message.text.strip()
            await session.commit()
        else:
            await reply_message(
                message,
                state,
                "Пришлите текст, логотип или <code>/skip</code>, если вотермарка не нужна.",
            )
            return

    await go_to_footer_step(message, state)


@router.message(OnboardingStates.setup_footer)
async def on_setup_footer(message: Message, state: FSMContext) -> None:
    channel_id = await _channel_id_from_state(state)
    if not channel_id:
        await state.clear()
        return

    if is_skip(message.text):
        await go_to_slots_step(message, state)
        return

    if not (message.text or message.caption):
        await reply_message(
            message,
            state,
            "Пришлите текст подписи или <code>/skip</code>.",
        )
        return

    factory = get_session_factory()
    async with factory() as session:
        channel = await session.get(Channel, channel_id)
        if channel:
            channel.footer_text = message_to_html(message)
            channel.footer_entities = entities_from_message(message)
            await session.commit()

    await go_to_slots_step(message, state)


@router.message(OnboardingStates.setup_slots)
async def on_setup_slots(message: Message, state: FSMContext) -> None:
    channel_id = await _channel_id_from_state(state)
    if not channel_id:
        await state.clear()
        return

    if is_skip(message.text):
        await go_to_jitter_step(message, state)
        return

    try:
        times = parse_slots_input(message.text or "")
    except ValueError as exc:
        await reply_message(message, state, slots_error_message(exc))
        return

    factory = get_session_factory()
    async with factory() as session:
        channel = await session.get(Channel, channel_id)
        if channel:
            channel.smart_timing_slots = [{"time": t} for t in times]
            await session.commit()

    await go_to_jitter_step(message, state)


@router.callback_query(F.data.startswith("setup:jitter:"))
async def on_setup_jitter(callback: CallbackQuery, state: FSMContext) -> None:
    enabled = callback.data.endswith(":1")
    channel_id = await _channel_id_from_state(state)
    if not channel_id:
        await callback.answer("Сессия устарела", show_alert=True)
        return

    factory = get_session_factory()
    async with factory() as session:
        channel = await session.get(Channel, channel_id)
        if not channel:
            await reply_callback(callback, state, "Канал не найден.")
            await state.clear()
            return

        channel.schedule_jitter_enabled = enabled
        await session.commit()
        usernames = list(
            (
                await session.scalars(
                    select(CompetitorSource.source_username).where(
                        CompetitorSource.channel_id == channel_id,
                        CompetitorSource.is_active.is_(True),
                    )
                )
            ).all()
        )

    await go_to_competitors_step(callback, state, channel_id, usernames)
    await callback.answer()


@router.callback_query(F.data.startswith("comp:del:"))
async def on_competitor_delete(callback: CallbackQuery, state: FSMContext) -> None:
    _, _, channel_id, username = callback.data.split(":", 3)
    data = await state.get_data()
    back = competitors_back_mode(data.get("competitors_source"))
    factory = get_session_factory()
    async with factory() as session:
        row = await session.scalar(
            select(CompetitorSource).where(
                CompetitorSource.channel_id == int(channel_id),
                CompetitorSource.source_username == username,
            )
        )
        if row:
            await session.delete(row)
            await session.commit()
        remaining = (
            await session.execute(
                select(CompetitorSource.source_username).where(
                    CompetitorSource.channel_id == int(channel_id),
                    CompetitorSource.is_active.is_(True),
                )
            )
        ).scalars().all()

    await reply_callback(
        callback,
        state,
        SOURCES_HINT_UPDATED,
        reply_markup=competitors_kb(list(remaining), int(channel_id), back=back),
    )
    await callback.answer("Удалено")


@router.callback_query(F.data.startswith("comp:add:"))
async def on_competitor_add(callback: CallbackQuery, state: FSMContext) -> None:
    channel_id = int(callback.data.split(":")[-1])
    await state.update_data(channel_id=channel_id)
    await state.set_state(OnboardingStates.adding_competitor)
    await reply_callback(
        callback,
        state,
        "➕ Отправьте @username или ссылку:\n<code>https://t.me/channel</code>",
    )
    await callback.answer()


@router.message(OnboardingStates.adding_competitor)
async def on_competitor_link(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    channel_id = data.get("channel_id")
    username = normalize_channel_username(message.text or "")
    if not username or not channel_id:
        await reply_message(
            message,
            state,
            "❌ Некорректная ссылка.\n\nПример: <code>@channel</code> или <code>https://t.me/channel</code>",
        )
        return

    if not await validate_channel_username(message.bot, username):
        await reply_message(
            message,
            state,
            f"❌ Канал <code>@{username}</code> не найден в Telegram.\n\n"
            "Проверьте @username — канал должен быть публичным.",
        )
        return

    factory = get_session_factory()
    async with factory() as session:
        count = (
            await session.execute(
                select(CompetitorSource).where(
                    CompetitorSource.channel_id == channel_id,
                    CompetitorSource.is_active.is_(True),
                )
            )
        ).scalars().all()
        if len(count) >= 10:
            await reply_message(message, state, "❌ Лимит 10 источников.")
            return
        session.add(CompetitorSource(channel_id=channel_id, source_username=username))
        await session.commit()
        usernames = [c.source_username for c in count] + [username]

    await state.set_state(OnboardingStates.reviewing_competitors)
    data = await state.get_data()
    back = competitors_back_mode(data.get("competitors_source"))
    await reply_message(
        message,
        state,
        SOURCES_HINT_UPDATED,
        reply_markup=competitors_kb(usernames, channel_id, back=back),
    )


@router.callback_query(F.data.startswith("comp:back:"))
async def on_competitors_back(callback: CallbackQuery, state: FSMContext) -> None:
    channel_id = int(callback.data.split(":")[-1])
    await state.set_state(None)
    await reply_callback(
        callback,
        state,
        "⚙️ <b>Настройка канала</b>\n\nМожно поправить подпись, расписание или похожие каналы.",
        reply_markup=magic_report_kb(channel_id),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("comp:save:"))
async def on_competitors_save(callback: CallbackQuery, state: FSMContext) -> None:
    channel_id = int(callback.data.split(":")[-1])
    data = await state.get_data()
    source = data.get("competitors_source", "onboarding")
    factory = get_session_factory()
    async with factory() as session:
        channel = await session.get(Channel, channel_id)
        if channel and source == "onboarding":
            channel.onboarding_complete = True

        if source == "settings":
            from app.admin_bot.handlers.settings import build_settings_message

            rendered = await build_settings_message(session, callback.from_user.id, callback.bot)
            await session.commit()
            await state.set_state(None)
            if rendered:
                text, kb = rendered
                await reply_callback(
                    callback,
                    state,
                    f"✅ Похожие каналы сохранены.\n\n{text}",
                    reply_markup=kb,
                )
            else:
                await reply_callback(callback, state, "✅ Похожие каналы сохранены.")
            await callback.answer("Сохранено")
            return

        if source == "magic":
            await session.commit()
            await state.set_state(None)
            await reply_callback(
                callback,
                state,
                "✅ Похожие каналы сохранены.",
                reply_markup=magic_report_kb(channel_id),
            )
            await callback.answer("Сохранено")
            return

        usernames_count = 0
        summary = "✅ Настройка завершена."
        if channel:
            usernames_count = len(
                (
                    await session.scalars(
                        select(CompetitorSource.source_username).where(
                            CompetitorSource.channel_id == channel_id,
                            CompetitorSource.is_active.is_(True),
                        )
                    )
                ).all()
            )
            summary = format_setup_complete(channel, usernames_count=usernames_count)

        user = await referrals.ensure_user(session, callback.from_user.id)
        kb, _ = await build_main_keyboard(session, callback.bot, user.id)
        await session.commit()

    await state.set_state(None)
    await reply_callback(
        callback,
        state,
        summary if channel else "✅ Настройка завершена.",
        reply_markup=kb,
    )
    await callback.answer("Готово!")
