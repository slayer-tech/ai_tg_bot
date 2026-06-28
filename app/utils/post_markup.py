"""Разметка поста: inline-кнопка канала и отключение превью ссылок."""

from urllib.parse import urlparse

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions

DISABLE_LINK_PREVIEW = LinkPreviewOptions(is_disabled=True)

_BUTTON_TEXT_MAX = 64


def normalize_button_url(raw: str | None) -> str | None:
    """Приводит ссылку к формату, который принимает Telegram для inline-кнопок."""
    if not raw:
        return None
    url = raw.strip()
    if not url:
        return None

    if url.startswith("@"):
        handle = url.lstrip("@").split("/")[0]
        return f"https://t.me/{handle}" if handle else None

    lower = url.lower()
    if lower.startswith("t.me/") or lower.startswith("telegram.me/"):
        url = f"https://{url}"

    if not url.startswith(("http://", "https://")):
        if " " in url or "." not in url:
            return None
        url = f"https://{url}"

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return url


def resolve_inline_button(text: str | None, url: str | None) -> tuple[str, str] | None:
    """Возвращает (текст, url) для кнопки или None, если ссылка невалидна."""
    normalized = normalize_button_url(url)
    if not normalized:
        return None
    btn_text = (text or "").strip()[:_BUTTON_TEXT_MAX]
    if not btn_text:
        return None
    return btn_text, normalized


def post_button_kb(text: str, url: str) -> InlineKeyboardMarkup:
    pair = resolve_inline_button(text, url)
    if not pair:
        raise ValueError("invalid inline button")
    btn_text, btn_url = pair
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=btn_text, url=btn_url)]]
    )


def draft_preview_kb(
    draft_id: int,
    *,
    autodelete_hours: int | None,
    button_text: str | None,
    button_url: str | None,
    calendar_day: str | None = None,
    published: bool = False,
) -> InlineKeyboardMarkup:
    """Клавиатура превью: сначала кнопка поста как в канале, затем управление черновиком."""
    from app.admin_bot.keyboards import draft_kb, draft_published_kb

    rows: list[list[InlineKeyboardButton]] = []
    pair = resolve_inline_button(button_text, button_url)
    if pair:
        btn_text, btn_url = pair
        rows.append([InlineKeyboardButton(text=btn_text, url=btn_url)])
    if published:
        rows.extend(
            draft_published_kb(
                draft_id,
                autodelete_hours=autodelete_hours,
                calendar_day=calendar_day,
            ).inline_keyboard
        )
    else:
        rows.extend(draft_kb(draft_id, autodelete_hours).inline_keyboard)
        if calendar_day:
            rows.append(
                [InlineKeyboardButton(text="« К дню", callback_data=f"calendar:d:{calendar_day}")]
            )
    return InlineKeyboardMarkup(inline_keyboard=rows)
