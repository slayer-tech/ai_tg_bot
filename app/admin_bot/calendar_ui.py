"""Календарь постов: недели, дни, кнопки выбора."""

from collections import defaultdict
from datetime import date, datetime, time, timedelta

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Draft, DraftStatus
from app.scheduler.timing import MSK, format_time_msk, to_msk

WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
WEEKDAYS_FULL = [
    "Понедельник",
    "Вторник",
    "Среда",
    "Четверг",
    "Пятница",
    "Суббота",
    "Воскресенье",
]
POSTS_PER_PAGE = 6


def msk_today() -> date:
    return datetime.now(MSK).date()


def monday_of(d: date) -> date:
    return d - timedelta(days=d.weekday())


def week_dates(monday: date) -> list[date]:
    return [monday + timedelta(days=i) for i in range(7)]


def week_bounds(monday: date) -> tuple[datetime, datetime]:
    start = datetime.combine(monday, time.min, tzinfo=MSK)
    end = datetime.combine(monday + timedelta(days=6), time.max, tzinfo=MSK)
    return start, end


def format_week_range(monday: date) -> str:
    sunday = monday + timedelta(days=6)
    if monday.month == sunday.month:
        return f"{monday.strftime('%d')}–{sunday.strftime('%d.%m.%Y')}"
    return f"{monday.strftime('%d.%m')} – {sunday.strftime('%d.%m.%Y')}"


def format_day_title(d: date) -> str:
    return f"{WEEKDAYS_FULL[d.weekday()]}, {d.strftime('%d.%m.%Y')}"


def count_scheduled_published(drafts: list[Draft]) -> tuple[int, int]:
    scheduled = sum(1 for d in drafts if d.status == DraftStatus.SCHEDULED.value)
    published = sum(1 for d in drafts if d.status == DraftStatus.PUBLISHED.value)
    return scheduled, published


def group_drafts_by_msk_date(drafts: list[Draft]) -> dict[date, list[Draft]]:
    grouped: dict[date, list[Draft]] = defaultdict(list)
    for draft in drafts:
        if not draft.scheduled_at:
            continue
        grouped[to_msk(draft.scheduled_at).date()].append(draft)
    for day_drafts in grouped.values():
        day_drafts.sort(key=lambda d: d.scheduled_at or datetime.min.replace(tzinfo=MSK))
    return grouped


def draft_button_label(draft: Draft) -> str:
    icon = "✅" if draft.status == DraftStatus.PUBLISHED.value else "🕒"
    when = format_time_msk(draft.scheduled_at) if draft.scheduled_at else "??:??"
    preview = (draft.text or "").replace("\n", " ").strip()
    if not preview:
        preview = "🖼 фото" if draft.media_paths else "без текста"
    label = f"{icon} {when} · {preview}"
    return label[:64]


def day_button_label(d: date, scheduled: int, published: int) -> str:
    base = f"{WEEKDAYS[d.weekday()]} {d.strftime('%d.%m')}"
    if scheduled == 0 and published == 0:
        return f"{base} · —"
    parts: list[str] = []
    if scheduled:
        parts.append(f"🕒{scheduled}")
    if published:
        parts.append(f"✅{published}")
    return f"{base} · {' '.join(parts)}"


async def fetch_week_drafts(session: AsyncSession, channel_id: int, monday: date) -> list[Draft]:
    start, end = week_bounds(monday)
    stmt = (
        select(Draft)
        .where(
            Draft.channel_id == channel_id,
            Draft.status.in_([DraftStatus.SCHEDULED.value, DraftStatus.PUBLISHED.value]),
            Draft.scheduled_at.is_not(None),
            Draft.scheduled_at >= start,
            Draft.scheduled_at <= end,
        )
        .order_by(Draft.scheduled_at)
    )
    return list((await session.execute(stmt)).scalars().all())


async def has_drafts_outside_week(
    session: AsyncSession, channel_id: int, monday: date, *, before: bool
) -> bool:
    start, end = week_bounds(monday)
    if before:
        stmt = (
            select(Draft.id)
            .where(
                Draft.channel_id == channel_id,
                Draft.status.in_([DraftStatus.SCHEDULED.value, DraftStatus.PUBLISHED.value]),
                Draft.scheduled_at.is_not(None),
                Draft.scheduled_at < start,
            )
            .limit(1)
        )
    else:
        stmt = (
            select(Draft.id)
            .where(
                Draft.channel_id == channel_id,
                Draft.status.in_([DraftStatus.SCHEDULED.value, DraftStatus.PUBLISHED.value]),
                Draft.scheduled_at.is_not(None),
                Draft.scheduled_at > end,
            )
            .limit(1)
        )
    return (await session.execute(stmt)).first() is not None


def calendar_week_kb(
    monday: date,
    *,
    day_counts: dict[date, tuple[int, int]],
    has_prev: bool,
    has_next: bool,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for d in week_dates(monday):
        sched, pub = day_counts.get(d, (0, 0))
        rows.append(
            [
                InlineKeyboardButton(
                    text=day_button_label(d, sched, pub),
                    callback_data=f"calendar:d:{d.isoformat()}",
                )
            ]
        )

    nav: list[InlineKeyboardButton] = []
    if has_prev:
        prev_monday = monday - timedelta(days=7)
        nav.append(
            InlineKeyboardButton(text="◀️ Пред.", callback_data=f"calendar:w:{prev_monday.isoformat()}")
        )
    if has_next:
        next_monday = monday + timedelta(days=7)
        nav.append(
            InlineKeyboardButton(text="След. ▶️", callback_data=f"calendar:w:{next_monday.isoformat()}")
        )
    if nav:
        rows.append(nav)

    rows.append([InlineKeyboardButton(text="« Меню", callback_data="menu:planner")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def calendar_day_kb(
    day: date,
    drafts: list[Draft],
    *,
    page: int,
) -> InlineKeyboardMarkup:
    monday = monday_of(day)
    total = len(drafts)
    start = page * POSTS_PER_PAGE
    page_drafts = drafts[start : start + POSTS_PER_PAGE]

    rows: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text=draft_button_label(d), callback_data=f"calendar:post:{d.id}")]
        for d in page_drafts
    ]

    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(
            InlineKeyboardButton(text="◀️", callback_data=f"calendar:d:{day.isoformat()}:{page - 1}")
        )
    if start + POSTS_PER_PAGE < total:
        nav.append(
            InlineKeyboardButton(text="▶️", callback_data=f"calendar:d:{day.isoformat()}:{page + 1}")
        )
    if nav:
        rows.append(nav)

    rows.append([InlineKeyboardButton(text="« Неделя", callback_data=f"calendar:w:{monday.isoformat()}")])
    rows.append([InlineKeyboardButton(text="« Меню", callback_data="menu:planner")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_week_text(
    monday: date,
    drafts: list[Draft],
    *,
    channel_name: str,
) -> str:
    grouped = group_drafts_by_msk_date(drafts)
    week_sched, week_pub = count_scheduled_published(drafts)

    lines = [
        f"📅 <b>Календарь · {format_week_range(monday)}</b>",
        f"🕒 Запланировано: <b>{week_sched}</b> · ✅ Выложено: <b>{week_pub}</b>",
        "<i>Все времена — по Москве (МСК, UTC+3)</i>",
        "",
        "Нажмите день, чтобы открыть посты:",
        "",
    ]

    for d in week_dates(monday):
        day_drafts = grouped.get(d, [])
        sched, pub = count_scheduled_published(day_drafts)
        sched_part = f"🕒 {sched}" if sched else "🕒 0"
        pub_part = f"✅ {pub}" if pub else "✅ 0"
        lines.append(f"• {WEEKDAYS[d.weekday()]} {d.strftime('%d.%m')}: {sched_part} · {pub_part}")

    lines.extend(
        [
            "",
            f"📢 Канал: <b>{channel_name}</b>",
            "",
            "<i>Создать пост: меню → ручной / идея / тренды → 🕒 В расписание</i>",
        ]
    )
    return "\n".join(lines)


def build_day_text(day: date, drafts: list[Draft]) -> str:
    sched, pub = count_scheduled_published(drafts)
    lines = [
        f"📅 <b>{format_day_title(day)}</b>",
        f"🕒 Запланировано: <b>{sched}</b> · ✅ Выложено: <b>{pub}</b>",
        "<i>Время по Москве (МСК)</i>",
        "",
    ]
    if not drafts:
        lines.append("На этот день постов нет.")
    else:
        lines.append("Выберите пост для просмотра и редактирования:")
    return "\n".join(lines)
