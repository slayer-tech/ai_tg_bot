import logging
from datetime import datetime
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, Message

from app.admin_bot.channel_service import is_channel_operational
from app.admin_bot.keyboards import (
    ai_text_submenu_kb,
    aspect_kb,
    autodelete_kb,
    draft_ai_menu_kb,
    draft_cancel_kb,
    draft_edit_menu_kb,
    draft_more_menu_kb,
    draft_publish_menu_kb,
    main_menu_kb,
)
from app.admin_bot.states import ContentStates
from app.admin_bot.ui import replace_photo, replace_text, reply_callback, reply_message
from app.ai.image import ImageGenerator
from app.ai.prompts import BUTTON_TEXT_PROMPT
from app.ai.text import TextGenerator
from app.ai.vision import VisionAnalyzer
from app.config import get_settings
from app.database import get_session_factory
from app.database.models import Channel, Draft, DraftStatus
from app.autopilot.dedup_registry import unregister_content_dedup
from app.utils.footer import message_to_html, preview_with_footer
from app.utils.telegram_html import prepare_telegram_html
from app.ai.prompts import TELEGRAM_HTML_RULES
from app.utils.post_markup import DISABLE_LINK_PREVIEW, draft_preview_kb
from app.scheduler.timing import finalize_scheduled_time, format_schedule_msk, parse_schedule_input
from app.utils.input_formats import (
    BUTTON_TEXT_ERROR,
    BUTTON_TEXT_INPUT_PROMPT,
    URL_PROMPT,
    build_schedule_prompt,
    schedule_error_message,
)

logger = logging.getLogger(__name__)
router = Router(name="drafts")
settings = get_settings()
text_gen = TextGenerator(settings)
vision = VisionAnalyzer(settings)
image_gen = ImageGenerator(settings, Path("uploads/generated"))

_PUBLISHED_ALLOWED_ACTIONS = frozenset(
    {"autodelete", "ad_none", "ad_1", "ad_24", "ad_48", "delete", "back"}
)


def _truncate(text: str, limit: int = 1200) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[:limit] + "…"


def format_edit_text_prompt(current: str | None) -> str:
    body = _truncate(current or "") or "<i>— пусто —</i>"
    return (
        "✏️ <b>Новый текст поста</b>\n\n"
        "Отправьте замену одним сообщением — можно с <b>жирным</b>, <i>курсивом</i> и ссылками.\n\n"
        "━━━━━━━━━━━━━━━━\n"
        "📄 <b>Сейчас в черновике:</b>\n"
        f"{body}"
    )


async def send_draft_preview(
    bot: Bot,
    chat_id: int,
    draft_id: int,
    state: FSMContext | None = None,
    *,
    drop_message: Message | None = None,
    calendar_day: str | None = None,
) -> None:
    if state:
        await state.set_state(None)
        data = await state.get_data()
        if not calendar_day:
            calendar_day = data.get("calendar_day")
    factory = get_session_factory()
    async with factory() as session:
        draft = await session.get(Draft, draft_id)
        if not draft:
            return
        channel = await session.get(Channel, draft.channel_id)
        caption = preview_with_footer(draft.text, channel)
        is_published = draft.status == DraftStatus.PUBLISHED.value
        if is_published:
            caption = f"✅ <b>Опубликовано в канале</b>\n\n{caption}"
        if draft.autodelete_hours:
            caption += f"\n\n⏱ Удалится через <b>{draft.autodelete_hours} ч</b> после публикации"
        if draft.scheduled_at and draft.status == DraftStatus.SCHEDULED.value:
            caption += f"\n\n🕒 Публикация: <b>{format_schedule_msk(draft.scheduled_at)}</b>"
        kb = draft_preview_kb(
            draft_id,
            autodelete_hours=draft.autodelete_hours,
            button_text=draft.inline_button_text,
            button_url=draft.inline_button_url,
            calendar_day=calendar_day,
            published=is_published,
        )
        if draft.media_paths:
            await replace_photo(
                bot,
                chat_id,
                state,
                FSInputFile(draft.media_paths[0]),
                caption=caption,
                reply_markup=kb,
                drop_message=drop_message,
            )
        else:
            await replace_text(
                bot,
                chat_id,
                state,
                caption,
                reply_markup=kb,
                link_preview_options=DISABLE_LINK_PREVIEW,
                drop_message=drop_message,
            )


@router.callback_query(F.data.startswith("draft:"))
async def on_draft_action(callback: CallbackQuery, state: FSMContext) -> None:
    parts = callback.data.split(":")
    draft_id = int(parts[1])
    action = parts[2]

    factory = get_session_factory()
    async with factory() as session:
        draft = await session.get(Draft, draft_id)
        if not draft:
            await callback.answer("Черновик не найден", show_alert=True)
            return

        if draft.status == DraftStatus.PUBLISHED.value and action not in _PUBLISHED_ALLOWED_ACTIONS:
            await callback.answer("Пост уже в канале — доступны только удаление и автоудаление", show_alert=True)
            return

        if action == "menu_edit":
            await reply_callback(
                callback,
                state,
                "✏️ <b>Редактирование</b>\n\nЧто изменить?",
                reply_markup=draft_edit_menu_kb(draft_id),
            )
            await callback.answer()
            return

        if action == "menu_ai":
            await reply_callback(
                callback,
                state,
                "🤖 <b>ИИ-инструменты</b>\n\nВыберите действие:",
                reply_markup=draft_ai_menu_kb(draft_id),
            )
            await callback.answer()
            return

        if action == "menu_publish":
            await reply_callback(
                callback,
                state,
                "🚀 <b>Публикация</b>\n\nКак выкладываем?",
                reply_markup=draft_publish_menu_kb(draft_id),
            )
            await callback.answer()
            return

        if action == "menu_more":
            await reply_callback(
                callback,
                state,
                "⚙️ <b>Дополнительно</b>",
                reply_markup=draft_more_menu_kb(draft_id, draft.autodelete_hours),
            )
            await callback.answer()
            return

        if action == "autodelete":
            await reply_callback(
                callback,
                state,
                "⏱ <b>Автоудаление из канала</b>\n\n"
                "По умолчанию пост остаётся навсегда.\n"
                "Можно удалить автоматически через 1, 24 или 48 часов после публикации.",
                reply_markup=autodelete_kb(draft_id, draft.autodelete_hours),
            )
            await callback.answer()
            return

        if action in {"ad_none", "ad_1", "ad_24", "ad_48"}:
            hours_map = {"ad_none": None, "ad_1": 1, "ad_24": 24, "ad_48": 48}
            draft.autodelete_hours = hours_map[action]
            await session.commit()
            await send_draft_preview(
                callback.bot, callback.message.chat.id, draft_id, state, drop_message=callback.message
            )
            await callback.answer("Сохранено")
            return

        if action == "delete":
            if (
                draft.source_type == "trend"
                and draft.trend_dedup_hash
                and draft.status != DraftStatus.PUBLISHED.value
            ):
                await unregister_content_dedup(session, draft.channel_id, draft.trend_dedup_hash)
            if draft.status == DraftStatus.PUBLISHED.value and draft.published_message_id:
                channel = await session.get(Channel, draft.channel_id)
                if channel:
                    try:
                        await callback.bot.delete_message(
                            channel.telegram_chat_id,
                            draft.published_message_id,
                        )
                    except Exception as exc:
                        logger.warning("Could not delete published message %s: %s", draft.id, exc)
            draft.status = DraftStatus.DELETED.value
            await session.commit()
            await state.set_state(None)
            data = await state.get_data()
            calendar_day = data.get("calendar_day")
            if calendar_day:
                from datetime import date

                from app.admin_bot.handlers.calendar import _show_day

                await _show_day(callback, state, date.fromisoformat(calendar_day))
            else:
                await reply_callback(
                    callback,
                    state,
                    "🗑 Пост удалён.",
                    reply_markup=main_menu_kb(),
                )
            await callback.answer()
            return

        if action == "edit_text":
            await state.set_state(ContentStates.editing_text)
            await state.update_data(draft_id=draft_id)
            await reply_callback(
                callback,
                state,
                format_edit_text_prompt(draft.text),
                reply_markup=draft_cancel_kb(draft_id),
            )
            await callback.answer()
            return

        if action == "edit_image":
            await state.set_state(ContentStates.editing_image)
            await state.update_data(draft_id=draft_id)
            await reply_callback(
                callback,
                state,
                "🖼 <b>Новая картинка</b>\n\nПришлите фото, которое заменит текущее.",
                reply_markup=draft_cancel_kb(draft_id),
            )
            await callback.answer()
            return

        if action == "edit_button":
            await state.set_state(ContentStates.editing_button_url)
            await state.update_data(draft_id=draft_id)
            current = ""
            if draft.inline_button_text and draft.inline_button_url:
                current = f"\n\nСейчас: <a href=\"{draft.inline_button_url}\">{draft.inline_button_text}</a>"
            await reply_callback(
                callback,
                state,
                f"{URL_PROMPT}{current}",
                reply_markup=draft_cancel_kb(draft_id),
            )
            await callback.answer()
            return

        if action == "ai_text":
            await reply_callback(
                callback,
                state,
                "🤖 <b>ИИ-правка текста</b>\n\nВыберите, что сделать:",
                reply_markup=ai_text_submenu_kb(draft_id),
            )
            await callback.answer()
            return

        if action in {"ai_short", "ai_humor"}:
            instruction = "Сделай текст короче на 30%." if action == "ai_short" else "Добавь лёгкий юмор, без кринжа."
            draft.text = prepare_telegram_html(
                await text_gen.generate(
                    f"{instruction}\n\nТекст:\n{draft.text}",
                    system=f"Сохрани смысл и HTML-разметку Telegram.\n\n{TELEGRAM_HTML_RULES}",
                )
            )
            await session.commit()
            await send_draft_preview(
                callback.bot, callback.message.chat.id, draft_id, state, drop_message=callback.message
            )
            await callback.answer("Текст обновлён")
            return

        if action == "ai_image":
            if draft.media_paths:
                channel = await session.get(Channel, draft.channel_id)
                source = draft.media_paths[0]
                context = draft.image_prompt or await vision.describe_for_edit(source)
                draft.media_paths = [
                    await image_gen.uniqueify_image(
                        source,
                        context=context,
                        watermark_logo=channel.watermark_logo_path if channel else None,
                        watermark_text=channel.watermark_text if channel else None,
                    )
                ]
                draft.image_prompt = context
                await session.commit()
                await send_draft_preview(
                    callback.bot, callback.message.chat.id, draft_id, state, drop_message=callback.message
                )
                await callback.answer("Картинка доработана")
                return
            await state.update_data(draft_id=draft_id, image_prompt=draft.image_prompt or draft.text)
            await reply_callback(
                callback,
                state,
                "Нет исходной картинки — выберите формат для новой:",
                reply_markup=aspect_kb(draft_id),
            )
            await callback.answer()
            return

        if action == "schedule":
            await state.set_state(ContentStates.scheduling)
            await state.update_data(draft_id=draft_id)
            await reply_callback(
                callback,
                state,
                build_schedule_prompt(),
                reply_markup=draft_cancel_kb(draft_id),
            )
            await callback.answer()
            return

        if action == "publish":
            channel = await session.get(Channel, draft.channel_id)
            if not channel or not is_channel_operational(channel):
                await callback.answer("Канал отключён", show_alert=True)
                return
            from app.scheduler.jobs import SchedulerService

            scheduler = SchedulerService(get_session_factory(), callback.bot)
            await scheduler._publish_draft(session, draft, channel.telegram_chat_id)
            await session.commit()
            await send_draft_preview(
                callback.bot,
                callback.message.chat.id,
                draft_id,
                state,
                drop_message=callback.message,
            )
            await callback.answer("Опубликовано")
            return

        if action == "back":
            await send_draft_preview(
                callback.bot, callback.message.chat.id, draft_id, state, drop_message=callback.message
            )
            await callback.answer()


@router.message(ContentStates.editing_text)
async def on_edit_text(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    draft_id = data.get("draft_id")
    factory = get_session_factory()
    async with factory() as session:
        draft = await session.get(Draft, draft_id)
        if draft:
            draft.text = message_to_html(message)
            await session.commit()
    await send_draft_preview(message.bot, message.chat.id, draft_id, state)


@router.message(ContentStates.editing_image)
async def on_edit_image(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    draft_id = data.get("draft_id")
    if not message.photo:
        await reply_message(
            message,
            state,
            "❌ Нужно фото. Пришлите изображение или нажмите «Отмена».",
            reply_markup=draft_cancel_kb(draft_id),
        )
        return

    file = await message.bot.get_file(message.photo[-1].file_id)
    local = Path("uploads/manual") / f"draft{draft_id}_{file.file_unique_id}.jpg"
    local.parent.mkdir(parents=True, exist_ok=True)
    await message.bot.download_file(file.file_path, local)

    factory = get_session_factory()
    async with factory() as session:
        draft = await session.get(Draft, draft_id)
        if draft:
            draft.media_paths = [str(local)]
            await session.commit()
    await send_draft_preview(message.bot, message.chat.id, draft_id, state)


@router.message(ContentStates.editing_button_url)
async def on_edit_button_url(message: Message, state: FSMContext) -> None:
    from app.utils.input_formats import URL_ERROR
    from app.utils.post_markup import normalize_button_url

    data = await state.get_data()
    draft_id = data.get("draft_id")
    url = normalize_button_url(message.text)
    if not url:
        await reply_message(
            message,
            state,
            URL_ERROR,
            reply_markup=draft_cancel_kb(draft_id),
        )
        return
    await state.update_data(button_url=url)
    await state.set_state(ContentStates.editing_button_text)
    await reply_message(
        message,
        state,
        BUTTON_TEXT_INPUT_PROMPT,
        reply_markup=draft_cancel_kb(draft_id),
    )


@router.message(ContentStates.editing_button_text)
async def on_edit_button_text(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    draft_id = data.get("draft_id")
    url = data.get("button_url")
    btn_text = (message.text or "").strip()
    if btn_text != "/auto" and (not btn_text or len(btn_text) > 64):
        await reply_message(
            message,
            state,
            BUTTON_TEXT_ERROR,
            reply_markup=draft_cancel_kb(draft_id),
        )
        return
    if btn_text == "/auto":
        factory = get_session_factory()
        async with factory() as session:
            draft = await session.get(Draft, draft_id)
            btn_text = await text_gen.generate(
                BUTTON_TEXT_PROMPT.format(url=url, context=draft.text if draft else ""),
                system="Верни только текст кнопки.",
            )
    from app.utils.input_formats import URL_ERROR
    from app.utils.post_markup import resolve_inline_button

    pair = resolve_inline_button(btn_text, url)
    if not pair:
        await reply_message(
            message,
            state,
            URL_ERROR,
            reply_markup=draft_cancel_kb(draft_id),
        )
        return

    btn_text, url = pair
    factory = get_session_factory()
    async with factory() as session:
        draft = await session.get(Draft, draft_id)
        if draft:
            draft.inline_button_url = url
            draft.inline_button_text = btn_text
            await session.commit()
    await send_draft_preview(message.bot, message.chat.id, draft_id, state)


@router.message(ContentStates.scheduling)
async def on_schedule(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    draft_id = data.get("draft_id")
    try:
        scheduled = parse_schedule_input(message.text.strip())
    except ValueError as exc:
        await reply_message(
            message,
            state,
            schedule_error_message(exc),
            reply_markup=draft_cancel_kb(draft_id),
        )
        return

    factory = get_session_factory()
    async with factory() as session:
        draft = await session.get(Draft, draft_id)
        channel = await session.get(Channel, draft.channel_id) if draft else None
        if not channel or not is_channel_operational(channel):
            await reply_message(message, state, "❌ Канал отключён. Публикация недоступна.")
            await state.clear()
            return
        jitter = channel.schedule_jitter_enabled if channel else True
        try:
            scheduled = finalize_scheduled_time(scheduled, jitter_enabled=jitter)
        except ValueError as exc:
            await reply_message(
                message,
                state,
                schedule_error_message(exc),
                reply_markup=draft_cancel_kb(draft_id),
            )
            return
        if draft:
            draft.scheduled_at = scheduled
            draft.status = DraftStatus.SCHEDULED.value
            draft.publish_attempts = 0
            await session.commit()

    jitter_note = (
        "\n<i>Рандомизация включена — время сдвинуто, но не раньше текущего по МСК.</i>"
        if jitter
        else "\n<i>Рандомизация времени выключена — публикация ровно в указанное время.</i>"
    )
    await state.set_state(None)
    await reply_message(
        message,
        state,
        f"🕒 Запланировано на <b>{format_schedule_msk(scheduled)}</b>{jitter_note}",
        reply_markup=main_menu_kb(),
    )
