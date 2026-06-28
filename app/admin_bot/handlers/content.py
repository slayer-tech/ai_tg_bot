import logging
from pathlib import Path

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, Message

from app.admin_bot.handlers.drafts import send_draft_preview
from app.admin_bot.keyboards import aspect_kb, connect_only_kb, exhausted_sources_kb, idea_mode_kb, main_menu_kb
from app.admin_bot.menu import build_main_keyboard
from app.admin_bot.states import ContentStates
from app.admin_bot.ui import reply_callback, reply_callback_photo, reply_message
from app.ai.image import ImageGenerator
from app.ai.prompts import IDEA_POST_PROMPT, TELEGRAM_HTML_RULES
from app.ai.text import TextGenerator
from app.ai.vision import VisionAnalyzer
from app.billing.channel_billing import billing_user_for_channel
from app.billing.credits import CreditsService, ReferralService
from app.config import get_settings
from app.database import get_session_factory
from app.admin_bot.channel_service import get_active_channel
from app.utils.footer import message_to_html
from app.utils.telegram_html import prepare_telegram_html
from app.database.models import Channel, Draft, DraftStatus

logger = logging.getLogger(__name__)
router = Router(name="content")
settings = get_settings()
text_gen = TextGenerator(settings)
vision = VisionAnalyzer(settings)
image_gen = ImageGenerator(settings, Path("uploads/generated"))
credits = CreditsService(settings)
referrals = ReferralService()


async def _require_channel_callback(
    callback: CallbackQuery, session, state: FSMContext
) -> Channel | None:
    channel = await get_active_channel(session, callback.from_user.id, callback.bot)
    if channel:
        return channel
    kb, _ = await build_main_keyboard(session, callback.bot, callback.from_user.id)
    await reply_callback(
        callback,
        state,
        "❌ Канал не подключён или отключён.\n\nПодключите канал или выберите другой в списке.",
        reply_markup=kb,
    )
    return None


async def _require_channel_message(
    message: Message, session, state: FSMContext
) -> Channel | None:
    channel = await get_active_channel(session, message.from_user.id, message.bot)
    if channel:
        return channel
    kb, _ = await build_main_keyboard(session, message.bot, message.from_user.id)
    await reply_message(
        message,
        state,
        "❌ Канал не подключён или отключён.\n\nПодключите канал или выберите другой в списке.",
        reply_markup=kb,
    )
    return None


@router.callback_query(F.data == "content:trend")
async def on_trend(callback: CallbackQuery, state: FSMContext) -> None:
    from app.parser.channel_parser import ChannelParser
    from app.parser.pipeline import ParserPipeline

    factory = get_session_factory()
    async with factory() as session:
        user = await referrals.ensure_user(session, callback.from_user.id, callback.from_user.username)
        channel = await _require_channel_callback(callback, session, state)
        if not channel:
            await callback.answer()
            return
        billing_user = await billing_user_for_channel(session, channel)
        if not billing_user or not credits.has_text_credit(billing_user, channel) or not credits.has_image_credit(
            billing_user, channel
        ):
            await callback.answer(
                credits.no_credits_message(billing_user or user, channel),
                show_alert=True,
            )
            return

        await reply_callback(callback, state, "⏳ Ищу вирусные посты в похожих каналах…")

        parser = ChannelParser(settings)
        if not parser.is_ready:
            await reply_callback(
                callback,
                state,
                "⚠️ <b>Парсер не настроен</b>\n\n"
                "Для «Из трендов» нужен ключ <code>TGDATA_API_KEY</code> (tgdata.io).\n"
                "Пока добавьте каналы через <b>✨ Похожие каналы</b> в меню "
                "или используйте 💡 По идее / ✍️ Ручной пост.",
                reply_markup=main_menu_kb(),
            )
            await callback.answer()
            return

        pipeline = ParserPipeline(parser, text_gen, vision, image_gen)
        draft = await pipeline.run_for_channel(session, channel.id, user.id)
        if draft is None and await pipeline.sources_exhausted(session, channel.id):
            await reply_callback(
                callback,
                state,
                "Похожие каналы исчерпаны.\n\n"
                "💡 Дай идею или добавь каналы через <b>✨ Похожие каналы</b>.\n"
                "Очередь приостановлена.",
                reply_markup=exhausted_sources_kb(),
            )
            await parser.close()
            await session.commit()
            await callback.answer()
            return

        if draft:
            await credits.consume_text(session, billing_user, channel)
            if draft.media_paths:
                await credits.consume_image(session, billing_user, channel)
        await session.commit()
        draft_id = draft.id if draft else None
        await parser.close()

    if draft_id:
        await send_draft_preview(callback.bot, callback.message.chat.id, draft_id, state)
    else:
        await reply_callback(
            callback,
            state,
            "Пока нет новых вирусных постов.\n\nПопробуйте позже или добавьте похожие каналы в меню.",
            reply_markup=main_menu_kb(),
        )
    await callback.answer()


@router.callback_query(F.data == "content:idea")
async def on_idea_menu(callback: CallbackQuery, state: FSMContext) -> None:
    factory = get_session_factory()
    async with factory() as session:
        if not await _require_channel_callback(callback, session, state):
            await callback.answer()
            return
    await reply_callback(
        callback,
        state,
        "💡 <b>По идее</b>\n\nВыберите режим:",
        reply_markup=idea_mode_kb(),
    )
    await callback.answer()


@router.callback_query(F.data == "idea:prompt")
async def on_idea_prompt(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(ContentStates.idea_prompt)
    await reply_callback(
        callback,
        state,
        "✍️ Напишите идею для поста.\n\n<i>Картинка на этом этапе не создаётся (экономия кредитов).</i>",
    )
    await callback.answer()


@router.message(ContentStates.idea_prompt)
async def on_idea_text(message: Message, state: FSMContext) -> None:
    await reply_message(message, state, "⏳ Генерирую текст…")
    factory = get_session_factory()
    async with factory() as session:
        user = await referrals.ensure_user(session, message.from_user.id, message.from_user.username)
        channel = await _require_channel_message(message, session, state)
        if not channel:
            return
        billing_user = await billing_user_for_channel(session, channel)
        if not billing_user or not credits.has_text_credit(billing_user, channel):
            await reply_message(
                message,
                state,
                credits.no_credits_message(billing_user or user, channel),
                reply_markup=main_menu_kb(),
            )
            return
        prompt = IDEA_POST_PROMPT.format(
            channel_description=channel.description or "",
            idea=message.text,
            telegram_html_rules=TELEGRAM_HTML_RULES,
        )
        text = prepare_telegram_html(await text_gen.generate(prompt))
        await credits.consume_text(session, billing_user, channel)
        draft = Draft(
            channel_id=channel.id,
            owner_id=user.id,
            status=DraftStatus.PENDING.value,
            source_type="idea",
            text=text,
        )
        session.add(draft)
        await session.commit()
        await session.refresh(draft)
        draft_id = draft.id

    await state.set_state(None)
    await send_draft_preview(message.bot, message.chat.id, draft_id, state)


@router.callback_query(F.data == "idea:reference")
async def on_idea_reference(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(ContentStates.reference_post)
    await reply_callback(
        callback,
        state,
        "📎 Перешлите референс-пост (текст + картинка).\n\nИИ перепишет текст и доработает изображение.",
    )
    await callback.answer()


@router.message(ContentStates.reference_post)
async def on_reference_post(message: Message, state: FSMContext) -> None:
    await reply_message(message, state, "⏳ Обрабатываю референс…")
    factory = get_session_factory()
    async with factory() as session:
        user = await referrals.ensure_user(session, message.from_user.id, message.from_user.username)
        channel = await _require_channel_message(message, session, state)
        if not channel:
            return
        billing_user = await billing_user_for_channel(session, channel)
        if not billing_user or not credits.has_text_credit(billing_user, channel) or not credits.has_image_credit(
            billing_user, channel
        ):
            await reply_message(
                message,
                state,
                credits.no_credits_message(billing_user or user, channel),
                reply_markup=main_menu_kb(),
            )
            return

        ref_text = message_to_html(message)
        style = channel.writing_style or channel.description or "нейтральный"
        text = await vision.rewrite_from_reference(ref_text, style, text_gen=text_gen)
        media_paths: list[str] = []
        if message.photo:
            file = await message.bot.get_file(message.photo[-1].file_id)
            local = Path("uploads/refs") / f"{message.from_user.id}_{file.file_unique_id}.jpg"
            local.parent.mkdir(parents=True, exist_ok=True)
            await message.bot.download_file(file.file_path, local)
            edit_context = await vision.describe_for_edit(str(local))
            unique = await image_gen.uniqueify_image(
                str(local),
                context=edit_context,
                watermark_logo=channel.watermark_logo_path,
                watermark_text=channel.watermark_text,
            )
            media_paths = [unique]
        await credits.consume_text(session, billing_user, channel)
        if media_paths:
            await credits.consume_image(session, billing_user, channel)
        draft = Draft(
            channel_id=channel.id,
            owner_id=user.id,
            status=DraftStatus.PENDING.value,
            source_type="reference",
            text=text,
            media_paths=media_paths,
        )
        session.add(draft)
        await session.commit()
        await session.refresh(draft)
        draft_id = draft.id

    await state.set_state(None)
    await send_draft_preview(message.bot, message.chat.id, draft_id, state)


@router.callback_query(F.data == "content:manual")
async def on_manual(callback: CallbackQuery, state: FSMContext) -> None:
    factory = get_session_factory()
    async with factory() as session:
        if not await _require_channel_callback(callback, session, state):
            await callback.answer()
            return
    await state.set_state(ContentStates.manual_text)
    await reply_callback(
        callback,
        state,
        "✍️ <b>Ручной пост</b>\n\n"
        "Напишите текст поста (можно с форматированием) или отправьте <code>/skip</code>",
    )
    await callback.answer()


@router.message(ContentStates.manual_text)
async def on_manual_text(message: Message, state: FSMContext) -> None:
    if (message.text or "").strip() == "/skip":
        text = ""
    else:
        text = message_to_html(message)
    await state.update_data(manual_text=text)
    await state.set_state(ContentStates.manual_media)
    await reply_message(message, state, "📎 Прикрепите фото/видео или отправьте <code>/skip</code>")


@router.message(ContentStates.manual_media)
async def on_manual_media(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    text = data.get("manual_text", "")
    media_paths: list[str] = []

    if message.photo:
        file = await message.bot.get_file(message.photo[-1].file_id)
        local = Path("uploads/manual") / f"{message.from_user.id}_{file.file_unique_id}.jpg"
        local.parent.mkdir(parents=True, exist_ok=True)
        await message.bot.download_file(file.file_path, local)
        media_paths = [str(local)]
    elif message.text and message.text.strip() != "/skip":
        await reply_message(message, state, "Отправьте медиа или <code>/skip</code>")
        return

    factory = get_session_factory()
    async with factory() as session:
        user = await referrals.ensure_user(session, message.from_user.id, message.from_user.username)
        channel = await _require_channel_message(message, session, state)
        if not channel:
            return
        draft = Draft(
            channel_id=channel.id,
            owner_id=user.id,
            status=DraftStatus.PENDING.value,
            source_type="manual",
            text=text,
            media_paths=media_paths,
        )
        session.add(draft)
        await session.commit()
        await session.refresh(draft)
        draft_id = draft.id

    await state.set_state(None)
    await send_draft_preview(message.bot, message.chat.id, draft_id, state)


@router.callback_query(F.data.startswith("aspect:"))
async def on_aspect_chosen(callback: CallbackQuery, state: FSMContext) -> None:
    aspect = callback.data.split(":")[1]
    data = await state.get_data()
    prompt = data.get("image_prompt", "Иллюстрация для Telegram-поста")
    factory = get_session_factory()
    async with factory() as session:
        user = await referrals.ensure_user(session, callback.from_user.id, callback.from_user.username)
        channel = await get_active_channel(session, callback.from_user.id, callback.bot)
        billing_user = await billing_user_for_channel(session, channel) if channel else None
        if not billing_user or not credits.has_image_credit(billing_user, channel):
            await callback.answer("Нет кредитов на картинки", show_alert=True)
            return
        path = await image_gen.generate(prompt, aspect=aspect)
        await credits.consume_image(session, billing_user, channel)
        draft_id = data.get("draft_id")
        if draft_id:
            draft = await session.get(Draft, draft_id)
            if draft:
                draft.media_paths = [path]
        await session.commit()
    draft_id = data.get("draft_id")
    if draft_id:
        await send_draft_preview(callback.bot, callback.message.chat.id, draft_id, state)
    else:
        await reply_callback_photo(callback, state, FSInputFile(path), caption="🎨 Картинка готова")
    await state.set_state(None)
    await callback.answer()
