"""Склейка основного текста поста и форматированной подписи канала."""

from __future__ import annotations

import html
import re
from typing import TYPE_CHECKING

from app.utils.telegram_html import prepare_telegram_html

if TYPE_CHECKING:
    from aiogram.types import Message

    from app.database.models import Channel


def escape_html(text: str) -> str:
    return html.escape(text, quote=False)


def message_to_html(message: Message) -> str:
    """Конвертирует текст сообщения с entities в HTML (aiogram)."""
    if message.html_text:
        return message.html_text
    if message.text:
        return escape_html(message.text)
    if message.caption:
        return escape_html(message.caption)
    return ""


def entities_from_message(message: Message) -> list[dict]:
    """Сериализует entities из aiogram-сообщения для хранения в JSONB."""
    entities = message.entities or message.caption_entities or []
    result: list[dict] = []
    for ent in entities:
        data = {
            "type": ent.type,
            "offset": ent.offset,
            "length": ent.length,
        }
        if ent.url:
            data["url"] = ent.url
        if ent.language:
            data["language"] = ent.language
        if ent.custom_emoji_id:
            data["custom_emoji_id"] = ent.custom_emoji_id
        result.append(data)
    return result


def compose_post_text(body: str | None, channel: Channel | None) -> str:
    """Склеивает тело поста и footer канала, готовит HTML для Telegram."""
    main = prepare_telegram_html((body or "").strip())
    footer = prepare_telegram_html((channel.footer_text or "").strip()) if channel else ""
    if not footer:
        return main
    if not main:
        return footer
    return f"{main}\n\n{footer}"


def preview_with_footer(body: str | None, channel: Channel | None) -> str:
    """Текст для превью черновика с визуальным разделителем подписи."""
    main = prepare_telegram_html((body or "").strip()) or "(без текста)"
    footer = prepare_telegram_html((channel.footer_text or "").strip()) if channel else ""
    if not footer:
        return main
    return f"{main}\n\n<i>— подпись канала —</i>\n{footer}"


def normalize_suffix(text: str) -> str:
    """Нормализует хвост поста для сравнения (без учёта регистра пробелов)."""
    cleaned = re.sub(r"\s+", " ", text.strip().lower())
    return cleaned


def extract_tail_lines(html_text: str, line_count: int) -> str:
    lines = [ln.strip() for ln in html_text.strip().splitlines() if ln.strip()]
    if not lines:
        return ""
    return "\n".join(lines[-line_count:])
