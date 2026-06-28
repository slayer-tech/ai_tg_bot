from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from app.config import get_settings
from app.database.models import Channel


def main_menu_kb(
    active: Channel | None = None,
    channels: list[Channel] | None = None,
) -> InlineKeyboardMarkup:
    _ = channels
    settings = get_settings()
    rows: list[list[InlineKeyboardButton]] = []

    if settings.mini_app_url:
        rows.append(
            [
                InlineKeyboardButton(
                    text="📱 Открыть приложение",
                    web_app=WebAppInfo(url=settings.mini_app_url),
                )
            ]
        )

    if active:
        label = active.title or active.username or f"Канал #{active.id}"
        if len(label) > 28:
            label = label[:25] + "…"
        rows.append([InlineKeyboardButton(text=f"📢 {label}", callback_data="channel:list")])

    rows.append([InlineKeyboardButton(text="➕ Подключить канал", callback_data="channel:connect")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def connect_only_kb() -> InlineKeyboardMarkup:
    settings = get_settings()
    rows: list[list[InlineKeyboardButton]] = []
    if settings.mini_app_url:
        rows.append(
            [
                InlineKeyboardButton(
                    text="📱 Открыть приложение",
                    web_app=WebAppInfo(url=settings.mini_app_url),
                )
            ]
        )
    rows.append([InlineKeyboardButton(text="➕ Подключить канал", callback_data="channel:connect")])
    return InlineKeyboardMarkup(inline_keyboard=rows)
