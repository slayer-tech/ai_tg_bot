"""Autopilot: мастер настройки и команды /autopilot /queue /stats /next."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select

from app.admin_bot.channel_service import get_active_channel, is_channel_operational
from app.admin_bot.keyboards import (
    autopilot_manage_kb,
    autopilot_posts_kb,
    autopilot_queue_item_kb,
    autopilot_queue_kb,
    autopilot_style_kb,
    autopilot_weekdays_kb,
)
from app.admin_bot.states import AutopilotStates
from app.admin_bot.ui import reply_callback, reply_message
from app.autopilot.limits import (
    available_posts,
    get_owner_counters,
    max_generation_days,
    monthly_post_limit,
    posts_used,
    warn_posts_per_day,
)
from app.autopilot.queue_ops import publish_ready_item, reschedule_item
from app.autopilot.service import count_future_queue_days, get_or_create_config, next_ready_item, queue_stats
from app.autopilot.weekdays import ALL_DAYS_MASK, format_weekday_mask, toggle_day
from app.billing.credits import ReferralService
from app.config import get_settings
from app.database import get_session_factory
from app.database.models import AutopilotConfig, AutopilotQueueItem, AutopilotQueueStatus, Channel, Draft, User
from app.scheduler.timing import format_schedule_msk, parse_schedule_input, to_msk
from app.utils.input_formats import parse_slots_input, schedule_error_message, slots_error_message

logger = logging.getLogger(__name__)
router = Router(name="autopilot")
settings = get_settings()
referrals = ReferralService(settings)


async def _owner_counters_for_channel(session, channel_id: int):
    """Счётчики владельца канала (autopilot всегда тратит лимиты владельца)."""
    channel = await session.get(Channel, channel_id)
    if not channel:
        return None
    owner = await session.get(User, channel.owner_id)
    if not owner:
        return None
    return await get_owner_counters(session, owner, settings)


def _config_summary(config: AutopilotConfig, channel: Channel, *, future_days: int) -> str:
    times = ", ".join(config.publish_times or []) or "—"
    state = "активен" if config.enabled and not config.paused else "на паузе" if config.paused else "выключен"
    return (
        f"🚀 <b>Autopilot</b> — {state}\n\n"
        f"📢 Канал: <b>{channel.title or channel.username or channel.id}</b>\n"
        f"📅 Постов в день: <b>{config.posts_per_day}</b>\n"
        f"📆 Дни: <b>{format_weekday_mask(config.weekday_mask)}</b>\n"
        f"🕒 Время: <b>{times}</b> МСК\n"
        f"📦 Горизонт: <b>{config.generation_days}</b> дн.\n"
        f"⏭ В очереди вперёд: <b>{future_days}</b> дн."
    )


async def _require_channel(message_or_cb, state: FSMContext) -> Channel | None:
    factory = get_session_factory()
    user_id = message_or_cb.from_user.id
    bot = message_or_cb.bot
    async with factory() as session:
        await referrals.ensure_user(session, user_id, message_or_cb.from_user.username)
        channel = await get_active_channel(session, user_id, bot)
        await session.commit()
    if not channel:
        text = "Сначала подключите канал."
        if isinstance(message_or_cb, CallbackQuery):
            await reply_callback(message_or_cb, state, text)
        else:
            await reply_message(message_or_cb, state, text)
    return channel


async def show_autopilot_menu(target: Message | CallbackQuery, state: FSMContext) -> None:
    factory = get_session_factory()
    user_id = target.from_user.id
    async with factory() as session:
        channel = await get_active_channel(session, user_id, target.bot)
        if not channel:
            text = "Сначала подключите канал."
            if isinstance(target, CallbackQuery):
                await reply_callback(target, state, text)
            else:
                await reply_message(target, state, text)
            return

        config = await get_or_create_config(session, channel.id)
        future = await count_future_queue_days(session, channel.id)
        if config.enabled or config.posts_per_day > 1 or config.publish_times:
            text = _config_summary(config, channel, future_days=future)
            kb = autopilot_manage_kb(config.enabled, config.paused)
        else:
            text = (
                "🚀 <b>Autopilot</b>\n\n"
                "Автоматическая генерация и публикация постов из похожих каналов.\n\n"
                "Нажмите «Настроить», чтобы пройти мастер (4 шага)."
            )
            from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="⚙️ Настроить", callback_data="autopilot:setup")],
                    [InlineKeyboardButton(text="« Назад", callback_data="menu:autopilot")],
                ]
            )
        await session.commit()

    if isinstance(target, CallbackQuery):
        await reply_callback(target, state, text, reply_markup=kb)
    else:
        await reply_message(target, state, text, reply_markup=kb)


@router.message(Command("autopilot"))
async def cmd_autopilot(message: Message, state: FSMContext) -> None:
    await show_autopilot_menu(message, state)


@router.callback_query(F.data == "autopilot:menu")
async def on_autopilot_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await show_autopilot_menu(callback, state)
    await callback.answer()


@router.callback_query(F.data == "autopilot:setup")
async def on_setup_start(callback: CallbackQuery, state: FSMContext) -> None:
    channel = await _require_channel(callback, state)
    if not channel:
        await callback.answer()
        return
    await state.update_data(channel_id=channel.id, weekday_mask=ALL_DAYS_MASK)
    await state.set_state(AutopilotStates.posts_per_day)
    await reply_callback(
        callback,
        state,
        "<b>Шаг 1 из 4</b> — сколько постов в день?\n\nВыберите от 1 до 5:",
        reply_markup=autopilot_posts_kb(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("autopilot:ppd:"))
async def on_posts_per_day(callback: CallbackQuery, state: FSMContext) -> None:
    action = callback.data.split(":")[-1]
    if action == "confirm":
        data = await state.get_data()
        ppd = int(data.get("pending_ppd", 1))
    else:
        ppd = int(action)

    data = await state.get_data()
    factory = get_session_factory()
    async with factory() as session:
        await referrals.ensure_user(session, callback.from_user.id)
        counters = await _owner_counters_for_channel(session, data.get("channel_id"))
        limit = monthly_post_limit(counters, settings)
        warn = warn_posts_per_day(ppd, limit) if action != "confirm" else None
        await session.commit()

    if warn:
        from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

        await state.update_data(pending_ppd=ppd)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="✅ Подтвердить", callback_data="autopilot:ppd:confirm"),
                    InlineKeyboardButton(text="« Назад", callback_data="autopilot:setup"),
                ]
            ]
        )
        await reply_callback(callback, state, f"⚠️ {warn}", reply_markup=kb)
        await callback.answer()
        return

    await state.update_data(posts_per_day=ppd)
    await state.set_state(AutopilotStates.weekdays)
    data = await state.get_data()
    mask = int(data.get("weekday_mask", ALL_DAYS_MASK))
    text = "<b>Шаг 2 из 4</b> — дни публикации.\n\nНажмите, чтобы включить/выключить день:"
    await reply_callback(callback, state, text, reply_markup=autopilot_weekdays_kb(mask))
    await callback.answer()


@router.callback_query(F.data.startswith("autopilot:wd:"))
async def on_weekdays(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    mask = int(data.get("weekday_mask", ALL_DAYS_MASK))
    action = callback.data.split(":")[-1]
    if action == "done":
        if not mask:
            await callback.answer("Выберите хотя бы один день", show_alert=True)
            return
        await state.set_state(AutopilotStates.publish_times)
        ppd = data.get("posts_per_day", 1)
        await reply_callback(
            callback,
            state,
            f"<b>Шаг 3 из 4</b> — время публикации (МСК).\n\n"
            f"Введите до <b>{ppd}</b> времён через запятую.\n"
            f"<b>Пример:</b> <code>10:00, 14:00, 18:00</code>",
        )
        await callback.answer()
        return

    mask = toggle_day(mask, int(action))
    await state.update_data(weekday_mask=mask)
    await reply_callback(
        callback,
        state,
        "<b>Шаг 2 из 4</b> — дни публикации.\n\nНажмите, чтобы включить/выключить день:",
        reply_markup=autopilot_weekdays_kb(mask),
    )
    await callback.answer()


@router.message(AutopilotStates.publish_times)
async def on_publish_times(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    ppd = int(data.get("posts_per_day", 1))
    try:
        times = parse_slots_input(message.text or "")[:ppd]
        if not times:
            raise ValueError("empty")
    except ValueError as exc:
        await reply_message(message, state, slots_error_message(exc))
        return

    await state.update_data(publish_times=times)
    await state.set_state(AutopilotStates.generation_days)

    factory = get_session_factory()
    async with factory() as session:
        await referrals.ensure_user(session, message.from_user.id)
        counters = await _owner_counters_for_channel(session, data.get("channel_id"))
        avail = available_posts(counters, settings)
        max_days = max_generation_days(ppd, available=avail)
        await session.commit()

    await reply_message(
        message,
        state,
        f"<b>Шаг 4 из 4</b> — на сколько дней вперёд генерировать?\n\n"
        f"Доступно постов: <b>{avail}</b>\n"
        f"Максимум дней при {ppd} пост(ов)/день: <b>{max_days}</b>\n\n"
        f"💡 Для ниш, где важна <b>свежесть</b> (новости, крипто, события) — ставьте <b>1–2 дня</b>.\n"
        f"Для вечнозелёного контента — 5–7 дней.\n\n"
        f"Введите число от 1 до {max_days}:",
    )


@router.message(AutopilotStates.generation_days)
async def on_generation_days(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    ppd = int(data.get("posts_per_day", 1))
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await reply_message(message, state, "Введите целое число.")
        return
    days = int(raw)
    if days < 1:
        await reply_message(message, state, "Минимум 1 день.")
        return

    factory = get_session_factory()
    async with factory() as session:
        await referrals.ensure_user(session, message.from_user.id)
        counters = await _owner_counters_for_channel(session, data.get("channel_id"))
        avail = available_posts(counters, settings)
        max_days = max_generation_days(ppd, available=avail)
        if days > max_days:
            await reply_message(
                message,
                state,
                f"❌ Нужно {ppd * days} постов, доступно {avail}.\n"
                f"Максимум дней: <b>{max_days}</b>.",
            )
            return
        await session.commit()

    await state.update_data(generation_days=days)
    factory = get_session_factory()
    async with factory() as session:
        channel = await session.get(Channel, data["channel_id"])
        style = (channel.writing_style or "").strip() if channel else ""
        await session.commit()

    if style:
        await state.set_state(AutopilotStates.style_confirm)
        preview = style[:500] + ("…" if len(style) > 500 else "")
        await reply_message(
            message,
            state,
            f"<b>Стиль канала</b> (из анализа):\n\n<i>{preview}</i>\n\nОставить этот стиль?",
            reply_markup=autopilot_style_kb(),
        )
    else:
        await state.set_state(AutopilotStates.style_input)
        await reply_message(
            message,
            state,
            "Опишите стиль канала в 2–3 предложениях (тон, длина, аудитория):",
        )


@router.callback_query(F.data == "autopilot:style:keep")
async def on_style_keep(callback: CallbackQuery, state: FSMContext) -> None:
    await _finalize_setup(callback, state)
    await callback.answer()


@router.callback_query(F.data == "autopilot:style:change")
async def on_style_change(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AutopilotStates.style_input)
    await reply_callback(callback, state, "Опишите новый стиль канала в 2–3 предложениях:")
    await callback.answer()


@router.message(AutopilotStates.style_input)
async def on_style_input(message: Message, state: FSMContext) -> None:
    style = (message.text or "").strip()
    if len(style) < 10:
        await reply_message(message, state, "Слишком коротко — напишите 2–3 предложения.")
        return
    data = await state.get_data()
    factory = get_session_factory()
    async with factory() as session:
        channel = await session.get(Channel, data["channel_id"])
        if channel:
            channel.writing_style = style
        await session.commit()
    await _finalize_setup(message, state)


async def _finalize_setup(target: Message | CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    factory = get_session_factory()
    async with factory() as session:
        config = await get_or_create_config(session, data["channel_id"])
        config.posts_per_day = int(data["posts_per_day"])
        config.weekday_mask = int(data.get("weekday_mask", ALL_DAYS_MASK))
        config.publish_times = list(data.get("publish_times", []))
        config.generation_days = int(data["generation_days"])
        config.schedule_jitter_enabled = True
        config.enabled = True
        config.paused = False
        config.first_pipeline_at = datetime.now(timezone.utc) + timedelta(hours=1)
        config.last_pipeline_at = None
        await session.commit()

    await state.clear()
    text = (
        "✅ <b>Autopilot настроен.</b>\n\n"
        "⏳ <b>Первый парсинг похожих каналов — через ~1 час.</b>\n"
        "Так система не бьёт по API сразу после настройки, и у вас есть время "
        "проверить список источников в <b>✨ Похожие каналы</b>.\n\n"
        "Когда посты будут готовы — пришлём уведомление с кнопками в очередь и календарь.\n"
        "Дальше Autopilot сам пополняет очередь, пока впереди не больше <b>3 дней</b> контента."
    )
    if isinstance(target, CallbackQuery):
        await reply_callback(target, state, text)
    else:
        await reply_message(target, state, text)


@router.callback_query(F.data == "autopilot:pause")
async def on_pause(callback: CallbackQuery, state: FSMContext) -> None:
    await _set_paused(callback, state, True)
    await callback.answer("На паузе")


@router.callback_query(F.data == "autopilot:resume")
async def on_resume(callback: CallbackQuery, state: FSMContext) -> None:
    await _set_paused(callback, state, False)
    await callback.answer("Возобновлён")


async def _set_paused(callback: CallbackQuery, state: FSMContext, paused: bool) -> None:
    factory = get_session_factory()
    async with factory() as session:
        channel = await get_active_channel(session, callback.from_user.id, callback.bot)
        if not channel:
            return
        config = await get_or_create_config(session, channel.id)
        config.paused = paused
        config.enabled = True
        await session.commit()
    await show_autopilot_menu(callback, state)


@router.callback_query(F.data == "autopilot:disable")
async def on_disable(callback: CallbackQuery, state: FSMContext) -> None:
    factory = get_session_factory()
    async with factory() as session:
        channel = await get_active_channel(session, callback.from_user.id, callback.bot)
        if channel:
            config = await get_or_create_config(session, channel.id)
            config.enabled = False
            config.paused = True
        await session.commit()
    await reply_callback(callback, state, "🛑 Autopilot отключён — новые посты создаваться не будут.")
    await callback.answer()


@router.message(Command("queue"))
@router.callback_query(F.data == "autopilot:queue")
async def cmd_queue(event: Message | CallbackQuery, state: FSMContext) -> None:
    is_cb = isinstance(event, CallbackQuery)
    user_id = event.from_user.id
    factory = get_session_factory()
    async with factory() as session:
        channel = await get_active_channel(session, user_id, event.bot)
        if not channel:
            text = "Нет активного канала."
            if is_cb:
                await reply_callback(event, state, text)
                await event.answer()
            else:
                await reply_message(event, state, text)
            return

        items = (
            await session.scalars(
                select(AutopilotQueueItem)
                .where(
                    AutopilotQueueItem.channel_id == channel.id,
                    AutopilotQueueItem.status.in_(
                        [
                            AutopilotQueueStatus.PENDING.value,
                            AutopilotQueueStatus.GENERATING.value,
                            AutopilotQueueStatus.READY.value,
                        ]
                    ),
                )
                .order_by(AutopilotQueueItem.scheduled_at)
                .limit(20)
            )
        ).all()

        if not items:
            text = "📋 Очередь пуста. Дождитесь первого цикла autopilot."
            kb = autopilot_manage_kb(True, False)
        else:
            lines = ["📋 <b>Очередь Autopilot</b>\n"]
            by_day: dict[str, list] = {}
            for item in items:
                day = to_msk(item.scheduled_at).strftime("%d.%m.%Y")
                by_day.setdefault(day, []).append(item)
            status_label = {
                "ready": "готов",
                "generating": "генерируется",
                "pending": "в очереди",
                "failed": "ошибка",
            }
            for day, day_items in by_day.items():
                lines.append(f"\n<b>{day}</b>")
                for it in day_items:
                    st = status_label.get(it.status, it.status)
                    t = to_msk(it.scheduled_at).strftime("%H:%M")
                    lines.append(f"• {t} МСК — {st}")
            text = "\n".join(lines)
            kb = autopilot_queue_kb(items, channel.id)
        await session.commit()

    if is_cb:
        await reply_callback(event, state, text, reply_markup=kb)
        await event.answer()
    else:
        await reply_message(event, state, text, reply_markup=kb)


@router.message(Command("stats"))
@router.callback_query(F.data == "autopilot:stats")
async def cmd_stats(event: Message | CallbackQuery, state: FSMContext) -> None:
    is_cb = isinstance(event, CallbackQuery)
    factory = get_session_factory()
    async with factory() as session:
        channel = await get_active_channel(session, event.from_user.id, event.bot)
        user = await referrals.ensure_user(session, event.from_user.id)
        if not channel:
            text = "Нет активного канала."
            if is_cb:
                await reply_callback(event, state, text)
                await event.answer()
            else:
                await reply_message(event, state, text)
            return

        config = await get_or_create_config(session, channel.id)
        stats = await queue_stats(session, channel.id)
        future = await count_future_queue_days(session, channel.id)
        counters = await _owner_counters_for_channel(session, channel.id)
        limit = monthly_post_limit(counters, settings)
        used = posts_used(counters)
        er_rows = (
            await session.scalars(
                select(AutopilotQueueItem.er_score).where(
                    AutopilotQueueItem.channel_id == channel.id,
                    AutopilotQueueItem.er_score.is_not(None),
                )
            )
        ).all()
        avg_er = sum(er_rows) / len(er_rows) if er_rows else 0.0
        last = (
            format_schedule_msk(config.last_pipeline_at)
            if config.last_pipeline_at
            else "ещё не было"
        )
        next_parse = (
            format_schedule_msk(config.first_pipeline_at)
            if config.first_pipeline_at and not config.last_pipeline_at
            else "по правилу ≤3 дня вперёд"
        )
        text = (
            "📊 <b>Статистика Autopilot</b>\n\n"
            f"Постов в месяце: <b>{used}</b> / <b>{limit}</b>\n"
            f"Средний ER: <b>{avg_er:.2f}</b>\n"
            f"Дней вперёд в очереди: <b>{future}</b>\n"
            f"Готово: <b>{stats.get('ready', 0)}</b> · "
            f"В очереди: <b>{stats.get('pending', 0)}</b> · "
            f"Ошибки: <b>{stats.get('failed', 0)}</b>\n"
            f"Последний парсинг: {last}\n"
            f"Следующий парсинг: {next_parse}"
        )
        kb = autopilot_manage_kb(config.enabled, config.paused)
        await session.commit()

    if is_cb:
        await reply_callback(event, state, text, reply_markup=kb)
        await event.answer()
    else:
        await reply_message(event, state, text, reply_markup=kb)


@router.message(Command("next"))
@router.callback_query(F.data == "autopilot:next")
async def cmd_next(event: Message | CallbackQuery, state: FSMContext) -> None:
    is_cb = isinstance(event, CallbackQuery)
    factory = get_session_factory()
    from app.scheduler.jobs import SchedulerService

    async with factory() as session:
        channel = await get_active_channel(session, event.from_user.id, event.bot)
        if not channel:
            text = "Нет активного канала."
            if is_cb:
                await reply_callback(event, state, text)
            else:
                await reply_message(event, state, text)
            return

        item = await next_ready_item(session, channel.id)
        if not item:
            text = "Нет готовых постов для публикации."
            if is_cb:
                await reply_callback(event, state, text)
            else:
                await reply_message(event, state, text)
            return

        sched = SchedulerService(factory, event.bot, settings)

        async def publish_fn(sess, draft, chat_id):
            await sched._publish_draft(sess, draft, chat_id)

        draft = await publish_ready_item(session, item, channel, publish_fn=publish_fn)
        await session.commit()
        text = (
            f"✅ Опубликован пост из очереди.\n"
            f"Слот: {format_schedule_msk(item.scheduled_at)}"
            if draft
            else "Не удалось опубликовать."
        )

    if is_cb:
        await reply_callback(event, state, text)
        await event.answer()
    else:
        await reply_message(event, state, text)


@router.callback_query(F.data.startswith("autopilot:publish:"))
async def on_publish_item(callback: CallbackQuery, state: FSMContext) -> None:
    item_id = int(callback.data.split(":")[-1])
    factory = get_session_factory()
    from app.scheduler.jobs import SchedulerService

    async with factory() as session:
        item = await session.get(AutopilotQueueItem, item_id)
        if not item:
            await callback.answer("Слот не найден", show_alert=True)
            return
        channel = await session.get(Channel, item.channel_id)
        if not channel or not is_channel_operational(channel):
            await callback.answer("Канал отключён", show_alert=True)
            return
        sched = SchedulerService(factory, callback.bot, settings)

        async def publish_fn(sess, draft, chat_id):
            await sched._publish_draft(sess, draft, chat_id)

        draft = await publish_ready_item(session, item, channel, publish_fn=publish_fn)
        await session.commit()

    if draft:
        await reply_callback(callback, state, f"✅ Опубликовано: {format_schedule_msk(item.scheduled_at)}")
    else:
        await reply_callback(callback, state, "Пост ещё не готов.")
    await callback.answer()


@router.callback_query(F.data.startswith("autopilot:del:"))
async def on_delete_item(callback: CallbackQuery, state: FSMContext) -> None:
    item_id = int(callback.data.split(":")[-1])
    factory = get_session_factory()
    async with factory() as session:
        item = await session.get(AutopilotQueueItem, item_id)
        if item and item.status != AutopilotQueueStatus.PUBLISHED.value:
            if item.draft_id:
                draft = await session.get(Draft, item.draft_id)
                if draft:
                    await session.delete(draft)
            await session.delete(item)
        await session.commit()
    await cmd_queue(callback, state)


@router.callback_query(F.data.startswith("autopilot:item:"))
async def on_queue_item(callback: CallbackQuery, state: FSMContext) -> None:
    item_id = int(callback.data.split(":")[-1])
    factory = get_session_factory()
    async with factory() as session:
        item = await session.get(AutopilotQueueItem, item_id)
        if not item:
            await callback.answer("Не найден", show_alert=True)
            return
        status_label = {
            "ready": "✅ готов",
            "generating": "⏳ генерируется",
            "pending": "⏳ в очереди",
        }.get(item.status, item.status)
        preview = (item.source_text or "")[:200]
        text = (
            f"📌 <b>Слот</b> {format_schedule_msk(item.scheduled_at)}\n"
            f"Статус: {status_label}\n"
        )
        if preview:
            text += f"\n<i>{preview}…</i>"
        kb = autopilot_queue_item_kb(item.id)
        await session.commit()

    await reply_callback(callback, state, text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("autopilot:reschedule:"))
async def on_reschedule_start(callback: CallbackQuery, state: FSMContext) -> None:
    item_id = int(callback.data.split(":")[-1])
    await state.update_data(reschedule_item_id=item_id)
    await state.set_state(AutopilotStates.reschedule_time)
    await reply_callback(
        callback,
        state,
        "Введите новое время публикации (МСК):\n<code>ДД.ММ.ГГГГ ЧЧ:ММ</code>",
    )
    await callback.answer()


@router.message(AutopilotStates.reschedule_time)
async def on_reschedule_time(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    item_id = data.get("reschedule_item_id")
    if not item_id:
        await state.clear()
        return
    try:
        new_at = parse_schedule_input(message.text or "")
    except ValueError as exc:
        await reply_message(message, state, schedule_error_message(exc))
        return

    factory = get_session_factory()
    async with factory() as session:
        item = await session.get(AutopilotQueueItem, item_id)
        if item:
            await reschedule_item(session, item, new_at)
        await session.commit()

    await state.clear()
    await reply_message(message, state, f"✅ Слот перенесён на {format_schedule_msk(new_at)}")
