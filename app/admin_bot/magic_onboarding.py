"""Магический переезд: анализ канала через TGData.io."""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass

from aiogram import Bot
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.prompts import AD_DETECTION_SYSTEM_PROMPT, WRITING_STYLE_PROMPT
from app.ai.text import TextGenerator
from app.config import Settings
from app.database.models import Channel
from app.parser.channel_parser import ChannelParser
from app.parser.tgdata import TgdataMessage
from app.utils.footer import extract_tail_lines, normalize_suffix

logger = logging.getLogger(__name__)

MIN_POSTS_FOR_MAGIC = 30


@dataclass
class ChannelPostSnapshot:
    message_id: int
    text: str | None
    html_text: str
    created_at: object


@dataclass
class MagicOnboardingResult:
    timing_slots: list[str]
    writing_style: str | None
    footer_text: str | None
    posts_analyzed: int
    ads_filtered: int
    parser_used: bool
    insufficient_posts: bool = False
    posts_found: int = 0


from app.scheduler.timing import to_msk


def _to_snapshot(msg: TgdataMessage) -> ChannelPostSnapshot:
    text = msg.text or ""
    return ChannelPostSnapshot(
        message_id=msg.source_message_id,
        text=text,
        html_text=text,
        created_at=msg.created_at,
    )


def _round_to_hour(dt) -> int:
    msk = to_msk(dt)
    minute = msk.minute
    hour = msk.hour
    if minute >= 30:
        hour = (hour + 1) % 24
    return hour


def analyze_timing(posts: list[ChannelPostSnapshot]) -> list[str]:
    if not posts:
        return []
    hours = Counter(_round_to_hour(p.created_at) for p in posts)
    top = hours.most_common(4)
    if not top:
        return []
    selected = [h for h, _ in top[: max(2, min(4, len(top)))]]
    selected.sort()
    return [f"{h:02d}:00" for h in selected]


def detect_footer(posts: list[ChannelPostSnapshot]) -> str | None:
    if len(posts) < 3:
        return None

    candidates: Counter[str] = Counter()
    originals: dict[str, str] = {}

    for post in posts:
        for line_count in (3, 2, 1):
            tail = extract_tail_lines(post.html_text, line_count)
            if len(tail) < 8:
                continue
            key = normalize_suffix(tail)
            candidates[key] += 1
            originals.setdefault(key, tail)

    if not candidates:
        return None

    threshold = max(3, len(posts) // 3)
    best_key, count = candidates.most_common(1)[0]
    if count < threshold:
        return None
    return originals[best_key]


async def filter_ads_with_ai(
    text_gen: TextGenerator,
    posts: list[ChannelPostSnapshot],
) -> set[int]:
    if not posts:
        return set()

    payload = [{"id": p.message_id, "text": (p.text or "")[:2500]} for p in posts]
    import json

    try:
        raw = await text_gen.generate_json(
            json.dumps(payload, ensure_ascii=False),
            system=AD_DETECTION_SYSTEM_PROMPT,
        )
    except Exception as exc:
        logger.warning("Ad detection AI failed: %s", exc)
        return set()

    ad_ids: set[int] = set()
    items = raw if isinstance(raw, list) else raw.get("posts", []) if isinstance(raw, dict) else []
    for item in items:
        if isinstance(item, dict) and item.get("is_ad") is True:
            ad_ids.add(int(item["id"]))
    return ad_ids


async def analyze_writing_style(text_gen: TextGenerator, posts: list[ChannelPostSnapshot]) -> str | None:
    if not posts:
        return None
    sample = "\n\n---\n\n".join((p.text or "")[:1200] for p in posts[:12])
    try:
        return await text_gen.generate(sample, system=WRITING_STYLE_PROMPT)
    except Exception as exc:
        logger.warning("Writing style analysis failed: %s", exc)
        return None


async def magic_onboarding(
    session: AsyncSession,
    channel: Channel,
    *,
    settings: Settings,
    text_gen: TextGenerator,
    parser: ChannelParser | None = None,
) -> MagicOnboardingResult:
    posts: list[ChannelPostSnapshot] = []
    parser_used = False

    if parser and parser.is_ready and channel.username:
        try:
            raw = await parser.fetch_channel_posts(channel.username, limit=MIN_POSTS_FOR_MAGIC)
            posts = [_to_snapshot(m) for m in raw if m.text]
            parser_used = True
        except Exception as exc:
            logger.warning("TGData history fetch failed for %s: %s", channel.id, exc)

    if len(posts) < MIN_POSTS_FOR_MAGIC:
        return MagicOnboardingResult(
            timing_slots=[],
            writing_style=None,
            footer_text=None,
            posts_analyzed=0,
            ads_filtered=0,
            parser_used=parser_used,
            insufficient_posts=True,
            posts_found=len(posts),
        )

    ad_ids = await filter_ads_with_ai(text_gen, posts)
    content_posts = [p for p in posts if p.message_id not in ad_ids]

    footer = detect_footer(content_posts)
    slots = analyze_timing(content_posts)
    style = await analyze_writing_style(text_gen, content_posts)

    if footer and not channel.footer_text:
        channel.footer_text = footer
        channel.footer_entities = None
    if slots and not channel.smart_timing_slots:
        channel.smart_timing_slots = [{"time": t} for t in slots]
    if style:
        if not channel.writing_style:
            channel.writing_style = style
        if not channel.description:
            channel.description = style

    await session.flush()

    return MagicOnboardingResult(
        timing_slots=slots,
        writing_style=style,
        footer_text=footer,
        posts_analyzed=len(content_posts),
        ads_filtered=len(ad_ids),
        parser_used=parser_used,
        insufficient_posts=False,
        posts_found=len(posts),
    )


def format_insufficient_posts_message(posts_found: int, *, parser_used: bool) -> str:
    if posts_found == 0:
        body = (
            "В канале пока нет текстовых постов или TGData не вернул данные.\n"
            if parser_used
            else "Укажите <code>TGDATA_API_KEY</code> в .env для анализа истории канала.\n"
        )
    else:
        body = f"Сейчас в канале <b>{posts_found}</b> пост(ов).\n"

    return (
        "📭 <b>Недостаточно постов для автонастройки</b>\n\n"
        f"{body}"
        f"Для анализа расписания, стиля написания и подписи нужно минимум "
        f"<b>{MIN_POSTS_FOR_MAGIC}</b> публикаций.\n\n"
        "Когда наберёте — переподключите канал (перешлите пост снова).\n"
        "А пока всё можно настроить вручную кнопками ниже."
    )


def format_magic_report(channel: Channel, result: MagicOnboardingResult) -> str:
    slots = ", ".join(result.timing_slots) if result.timing_slots else "не определены"
    if result.timing_slots:
        slots += " МСК"
    style = result.writing_style or "Пока мало данных — добавьте похожие каналы и попробуйте снова."
    footer_block = result.footer_text or "Шаблон подписи внизу постов не обнаружен — вы пишете без него."

    api_note = ""
    if not result.parser_used:
        api_note = "\n\n<i>ℹ️ Для полного анализа истории канала добавьте TGDATA_API_KEY в .env</i>"

    return (
        "🚀 <b>Магический переезд завершён!</b>\n\n"
        "Я проанализировал ваш канал, отфильтровал рекламный мусор "
        f"({result.ads_filtered} постов) и настроил рабочую среду под ваш стиль. "
        f"Изучено контентных постов: <b>{result.posts_analyzed}</b>.\n\n"
        f"🕒 <b>Ваш тайминг публикаций:</b> Вы обычно выкладываете посты в: <b>{slots}</b>. "
        "Я уже забил эти слоты в ваше расписание!\n\n"
        f"✍️ <b>Как вы пишете:</b>\n{style}\n\n"
        f"🔗 <b>Подпись внизу постов:</b>\n{footer_block}\n\n"
        "Все настройки сохранены. Если я где-то ошибся — поправьте кнопками ниже:"
        f"{api_note}"
    )


async def run_magic_onboarding_background(
    session_factory: async_sessionmaker,
    bot: Bot,
    *,
    user_id: int,
    channel_id: int,
    settings: Settings,
) -> None:
    text_gen = TextGenerator(settings)
    parser = ChannelParser(settings)

    try:
        async with session_factory() as session:
            channel = await session.get(Channel, channel_id)
            if not channel:
                return
            result = await magic_onboarding(
                session,
                channel,
                settings=settings,
                text_gen=text_gen,
                parser=parser if parser.is_ready else None,
            )
            wizard_in_progress = not channel.onboarding_complete

            if result.insufficient_posts:
                report = format_insufficient_posts_message(
                    result.posts_found,
                    parser_used=result.parser_used,
                )
            else:
                report = format_magic_report(channel, result)
                channel.magic_onboarding_done = True
            await session.commit()

        if wizard_in_progress:
            return

        from app.admin_bot.keyboards import magic_report_kb

        await bot.send_message(user_id, report, reply_markup=magic_report_kb(channel_id))
    except Exception as exc:
        logger.exception("Magic onboarding failed for channel %s: %s", channel_id, exc)
        try:
            await bot.send_message(
                user_id,
                "⚠️ Не удалось завершить автоматический анализ канала. "
                "Продолжим настройку вручную — опишите тематику канала.",
            )
        except Exception:
            pass
    finally:
        await parser.close()
