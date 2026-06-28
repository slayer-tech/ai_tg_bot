"""Подготовка текста к публикации в Telegram с parse_mode=HTML."""

from __future__ import annotations

import html
import re

_MD_BOLD = re.compile(r"\*\*(.+?)\*\*", re.DOTALL)
_MD_ITALIC = re.compile(r"(?<!\*)\*([^*\n]+?)\*(?!\*)")
_MD_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)]+)\)")
_HAS_HTML_TAG = re.compile(r"</?[a-z][^>]*>", re.IGNORECASE)
_FENCE_RE = re.compile(r"^```(?:html)?\s*|\s*```$", re.IGNORECASE)


def prepare_telegram_html(text: str | None) -> str:
    """Нормализует текст: Markdown → HTML, убирает обёртки, готовит к parse_mode=HTML."""
    if not text:
        return ""

    result = text.strip()
    result = _FENCE_RE.sub("", result).strip()

    if not _HAS_HTML_TAG.search(result):
        result = _MD_LINK.sub(r'<a href="\2">\1</a>', result)
        result = _MD_BOLD.sub(r"<b>\1</b>", result)
        result = _MD_ITALIC.sub(r"<i>\1</i>", result)

    return result


def plain_to_telegram_html(text: str | None) -> str:
    """Экранирует plain-текст и сохраняет переносы строк."""
    if not text:
        return ""
    return escape_html(text)


def escape_html(text: str) -> str:
    return html.escape(text, quote=False)
