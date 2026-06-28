"""Мастер-рерайтер: один вызов ИИ → JSON (текст + картинка + категория)."""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass

from app.ai.master_rewriter_prompt import DEFAULT_PERSONA, build_master_rewriter_system
from app.ai.text import TextGenerator
from app.config import Settings, get_settings
from app.database.models import Channel
from app.utils.telegram_html import prepare_telegram_html
from app.utils.text_clean import clean_text_for_rewrite

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
FACT_RETRY_HINT = (
    "\n\nКРИТИЧНО: в рерайте обнаружены факты/цифры, которых не было в оригинале. "
    "Перепиши снова, используя ТОЛЬКО факты из источника."
)

_NUM_RE = re.compile(r"\d+[\d.,%]*")
_DATE_RE = re.compile(r"\b\d{1,2}[./]\d{1,2}[./]\d{2,4}\b|\b\d{4}\b")


@dataclass
class RewriteResult:
    rewritten_text: str | None
    image_prompt: str | None
    image_format: str | None
    category: str | None
    skipped: bool = False


def format_persona_profile(channel: Channel) -> str:
    if channel.writing_style and channel.writing_style.strip():
        return f"ТВОЙ СТИЛЬ ОБЩЕНИЯ (подражай этому автору):\n{channel.writing_style.strip()}"
    if channel.description and channel.description.strip():
        return (
            f"ТВОЙ СТИЛЬ (тематика канала):\n{channel.description.strip()}\n"
            f"{DEFAULT_PERSONA}"
        )
    return DEFAULT_PERSONA


def _extract_fact_tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for m in _NUM_RE.findall(text or ""):
        tokens.add(m.replace(",", "."))
    for m in _DATE_RE.findall(text or ""):
        tokens.add(m)
    return tokens


def _has_invented_facts(original: str, rewritten: str) -> bool:
    orig = _extract_fact_tokens(original)
    new = _extract_fact_tokens(rewritten)
    if not new:
        return False
    extra = new - orig
    significant = {t for t in extra if len(t) >= 2 and not re.fullmatch(r"0?\d", t)}
    return bool(significant)


def _build_user_prompt(
    *,
    original_text: str,
    media_type: str | None,
    has_image: bool,
) -> str:
    parts = [
        "Оригинальный пост из стороннего канала.",
        f"Тип медиа: {media_type or 'text'}",
    ]
    if has_image:
        parts.append("К посту приложено изображение — проанализируй его визуально.")
    parts.append("")
    parts.append("Текст оригинала:")
    parts.append(original_text or "(пусто)")
    return "\n".join(parts)


def _parse_rewrite_payload(raw: dict) -> RewriteResult:
    rewritten = raw.get("rewritten_text")
    if isinstance(rewritten, str):
        rewritten = prepare_telegram_html(rewritten.strip()) or None

    image_prompt = raw.get("image_prompt")
    if image_prompt in (None, "null", ""):
        image_prompt = None

    image_format = raw.get("image_format")
    if image_format in (None, "null", ""):
        image_format = None

    category = None  # категория определяется через DeepSeek отдельно

    skipped = rewritten is None and image_prompt is None
    return RewriteResult(
        rewritten_text=rewritten,
        image_prompt=image_prompt,
        image_format=image_format,
        category=category,
        skipped=skipped,
    )


def aspect_from_format(image_format: str | None) -> str:
    if image_format == "16:9":
        return "horizontal"
    if image_format in {"4:5", "9:16"}:
        return "vertical"
    return "square"


class PostRewriter:
    def __init__(self, text_gen: TextGenerator, *, deepseek=None):
        self.text_gen = text_gen
        self._deepseek = deepseek

    def _deepseek_client(self):
        if self._deepseek is None:
            from app.ai.deepseek import DeepSeekClient

            self._deepseek = DeepSeekClient(get_settings())
        return self._deepseek

    async def rewrite(
        self,
        original_text: str,
        channel: Channel,
        *,
        image_path: str | None = None,
        media_type: str | None = None,
    ) -> RewriteResult:
        cleaned = clean_text_for_rewrite(original_text or "")
        if media_type in {"sticker", "gif", "animation"}:
            return RewriteResult(None, None, None, None, skipped=True)

        system = build_master_rewriter_system(persona_profile=format_persona_profile(channel))
        user_prompt = _build_user_prompt(
            original_text=cleaned,
            media_type=media_type,
            has_image=bool(image_path),
        )

        last_error: Exception | None = None
        fact_retry = False

        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                prompt = user_prompt + (FACT_RETRY_HINT if fact_retry else "")
                raw = await self.text_gen.generate_json_multimodal(
                    prompt,
                    system=system,
                    image_path=image_path,
                )
                if not isinstance(raw, dict):
                    raise ValueError("expected JSON object")

                result = _parse_rewrite_payload(raw)
                if result.skipped:
                    return result

                if result.rewritten_text and _has_invented_facts(cleaned, result.rewritten_text):
                    logger.warning("Rewrite attempt %s: invented facts detected", attempt)
                    fact_retry = True
                    if attempt < MAX_ATTEMPTS:
                        continue

                try:
                    result.category = await self._deepseek_client().classify_category(cleaned)
                except Exception as exc:
                    logger.warning("DeepSeek category failed: %s", exc)

                return result
            except Exception as exc:
                last_error = exc
                logger.warning("Rewrite attempt %s failed: %s", attempt, exc)
                if attempt < MAX_ATTEMPTS:
                    await asyncio.sleep(2 ** attempt)

        logger.error("Rewrite failed after %s attempts: %s", MAX_ATTEMPTS, last_error)
        return RewriteResult(
            rewritten_text=cleaned or None,
            image_prompt=None,
            image_format=None,
            category=None,
        )
