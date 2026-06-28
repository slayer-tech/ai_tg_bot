import logging
from datetime import date

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from app.admin_bot.calendar_ui import (
    build_day_text,
    build_week_text,
    calendar_day_kb,
    calendar_week_kb,
    count_scheduled_published,
    fetch_week_drafts,
    group_drafts_by_msk_date,
    monday_of,
    msk_today,
    week_dates,
)
from app.admin_bot.channel_service import channel_label, get_active_channel
from app.admin_bot.handlers.drafts import send_draft_preview
from app.admin_bot.menu import build_main_keyboard
from app.admin_bot.ui import reply_callback
from app.database import get_session_factory
from app.database.models import Draft, DraftStatus
from app.scheduler.timing import to_msk

logger = logging.getLogger(__name__)
router = Router(name="calendar")


async def _show_week(callback: CallbackQuery, state: FSMContext, monday: date) -> None:
    factory = get_session_factory()
    async with factory() as session:
        channel = await get_active_channel(session, callback.from_user.id, callback.bot)
        if not channel:
            kb, _ = await build_main_keyboard(session, callback.bot, callback.from_user.id)
            await session.commit()
            await reply_callback(callback, state, "❌ Сначала подключите канал.", reply_markup=kb)
            await callback.answer()
            return

        drafts = await fetch_week_drafts(session, channel.id, monday)
        grouped = group_drafts_by_msk_date(drafts)
        day_counts = {d: count_scheduled_published(grouped.get(d, [])) for d in week_dates(monday)}

        has_prev = True
        has_next = True

        text = build_week_text(monday, drafts, channel_name=channel_label(channel))
        kb = calendar_week_kb(
            monday,
            day_counts=day_counts,
            has_prev=has_prev,
            has_next=has_next,
        )
        await session.commit()

    await reply_callback(callback, state, text, reply_markup=kb)
    await callback.answer()


async def _show_day(
    callback: CallbackQuery,
    state: FSMContext,
    day: date,
    *,
    page: int = 0,
) -> None:
    factory = get_session_factory()
    async with factory() as session:
        channel = await get_active_channel(session, callback.from_user.id, callback.bot)
        if not channel:
            kb, _ = await build_main_keyboard(session, callback.bot, callback.from_user.id)
            await session.commit()
            await reply_callback(callback, state, "❌ Сначала подключите канал.", reply_markup=kb)
            await callback.answer()
            return

        monday = monday_of(day)
        week_drafts = await fetch_week_drafts(session, channel.id, monday)
        grouped = group_drafts_by_msk_date(week_drafts)
        drafts = grouped.get(day, [])

        text = build_day_text(day, drafts)
        kb = calendar_day_kb(day, drafts, page=page)
        await session.commit()

    await reply_callback(callback, state, text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data == "calendar:week")
async def on_calendar_week(callback: CallbackQuery, state: FSMContext) -> None:
    await _show_week(callback, state, monday_of(msk_today()))


@router.callback_query(F.data.startswith("calendar:w:"))
async def on_calendar_week_offset(callback: CallbackQuery, state: FSMContext) -> None:
    monday = date.fromisoformat(callback.data.split(":", 2)[2])
    await _show_week(callback, state, monday)


@router.callback_query(F.data.startswith("calendar:d:"))
async def on_calendar_day(callback: CallbackQuery, state: FSMContext) -> None:
    parts = callback.data.split(":")
    day = date.fromisoformat(parts[2])
    page = int(parts[3]) if len(parts) > 3 else 0
    await _show_day(callback, state, day, page=page)


@router.callback_query(F.data.startswith("calendar:post:"))
async def on_calendar_post(callback: CallbackQuery, state: FSMContext) -> None:
    draft_id = int(callback.data.split(":")[2])
    factory = get_session_factory()
    async with factory() as session:
        draft = await session.get(Draft, draft_id)
        if not draft or draft.status not in (
            DraftStatus.SCHEDULED.value,
            DraftStatus.PUBLISHED.value,
        ):
            await callback.answer("Пост не найден", show_alert=True)
            return
        channel = await get_active_channel(session, callback.from_user.id, callback.bot)
        if not channel or draft.channel_id != channel.id:
            await callback.answer("Нет доступа", show_alert=True)
            return
        calendar_day = to_msk(draft.scheduled_at).date().isoformat() if draft.scheduled_at else None
        await session.commit()

    if state and calendar_day:
        await state.update_data(calendar_day=calendar_day)

    await send_draft_preview(
        callback.bot,
        callback.message.chat.id,
        draft_id,
        state,
        drop_message=callback.message,
        calendar_day=calendar_day,
    )
    await callback.answer()
