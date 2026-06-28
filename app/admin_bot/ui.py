"""Единый экран бота: удаляем предыдущее сообщение бота и шлём новое."""

import logging
from typing import Any

from aiogram import Bot
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, LinkPreviewOptions, Message

logger = logging.getLogger(__name__)

UI_MESSAGE_KEY = "ui_message_id"


async def _safe_delete(bot: Bot, chat_id: int, message_id: int | None) -> None:
    if not message_id:
        return
    try:
        await bot.delete_message(chat_id, message_id)
    except Exception as exc:
        logger.debug("Could not delete message %s: %s", message_id, exc)


async def _clear_stored_ui(bot: Bot, chat_id: int, state: FSMContext | None, *, skip_id: int | None = None) -> None:
    if not state:
        return
    data = await state.get_data()
    stored = data.get(UI_MESSAGE_KEY)
    if stored and stored != skip_id:
        await _safe_delete(bot, chat_id, stored)


async def replace_text(
    bot: Bot,
    chat_id: int,
    state: FSMContext | None,
    text: str,
    *,
    reply_markup=None,
    parse_mode: str = "HTML",
    link_preview_options: LinkPreviewOptions | None = None,
    drop_message: Message | None = None,
) -> Message:
    if drop_message:
        await _safe_delete(bot, chat_id, drop_message.message_id)
    await _clear_stored_ui(bot, chat_id, state, skip_id=drop_message.message_id if drop_message else None)
    msg = await bot.send_message(
        chat_id,
        text,
        reply_markup=reply_markup,
        parse_mode=parse_mode,
        link_preview_options=link_preview_options,
    )
    if state:
        await state.update_data(**{UI_MESSAGE_KEY: msg.message_id})
    return msg


async def replace_photo(
    bot: Bot,
    chat_id: int,
    state: FSMContext | None,
    photo: FSInputFile | str,
    *,
    caption: str | None = None,
    reply_markup=None,
    parse_mode: str = "HTML",
    drop_message: Message | None = None,
) -> Message:
    if drop_message:
        await _safe_delete(bot, chat_id, drop_message.message_id)
    await _clear_stored_ui(bot, chat_id, state, skip_id=drop_message.message_id if drop_message else None)
    msg = await bot.send_photo(
        chat_id,
        photo,
        caption=caption,
        reply_markup=reply_markup,
        parse_mode=parse_mode,
    )
    if state:
        await state.update_data(**{UI_MESSAGE_KEY: msg.message_id})
    return msg


async def reply_message(
    message: Message,
    state: FSMContext | None,
    text: str,
    **kwargs: Any,
) -> Message:
    return await replace_text(message.bot, message.chat.id, state, text, **kwargs)


async def reply_callback(
    callback: CallbackQuery,
    state: FSMContext | None,
    text: str,
    **kwargs: Any,
) -> Message:
    return await replace_text(
        callback.bot,
        callback.message.chat.id,
        state,
        text,
        drop_message=callback.message,
        **kwargs,
    )


async def reply_callback_photo(
    callback: CallbackQuery,
    state: FSMContext | None,
    photo: FSInputFile | str,
    **kwargs: Any,
) -> Message:
    return await replace_photo(
        callback.bot,
        callback.message.chat.id,
        state,
        photo,
        drop_message=callback.message,
        **kwargs,
    )
