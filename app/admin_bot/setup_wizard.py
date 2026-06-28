"""Пошаговая настройка канала после первого подключения."""

from __future__ import annotations

from pathlib import Path

from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.admin_bot.keyboards import onboarding_competitors_kb, onboarding_jitter_kb
from app.admin_bot.sources_ui import SOURCES_HINT, SOURCES_HINT_EMPTY
from app.admin_bot.states import OnboardingStates
from app.admin_bot.ui import reply_callback, reply_message
from app.database.models import Channel
from app.utils.input_formats import SLOTS_PROMPT

SKIP_TOKENS = frozenset({"/skip", "skip", "пропустить", "/пропустить", "—", "-"})

SETUP_INTRO = """✅ <b>Канал подключён!</b>

Пройдём короткую настройку — займёт пару минут.
Параллельно бот анализирует ваши посты (стиль, тайминг, подпись).

"""

SETUP_DESCRIPTION_PROMPT = """<b>Шаг 1 из 6 · Тематика канала</b>

Опишите канал в 1–3 предложениях: о чём пишете, для кого, тон общения.

<b>Пример:</b>
<i>Канал про нейросети и автоматизацию для предпринимателей. Короткие посты, без воды.</i>"""

SETUP_WATERMARK_PROMPT = """<b>Шаг 2 из 6 · Вотермарка на картинках</b>

Отправьте:
• текст — например <code>@mychannel</code>
• или PNG/JPG логотип

<i>Не нужна? Отправьте <code>/skip</code></i>"""

SETUP_FOOTER_PROMPT = """<b>Шаг 3 из 6 · Подпись внизу постов</b>

Пришлите текст подписи (footer) с форматированием — ссылки, жирный и т.д.

<i>Если подпись не нужна — <code>/skip</code>
Если бот уже нашёл подпись при анализе, можно пропустить.</i>"""

SETUP_SLOTS_PROMPT = f"""<b>Шаг 4 из 6 · Слоты публикаций</b>

{SLOTS_PROMPT}

<i>Не хотите задавать сейчас — <code>/skip</code>
Бот может предложить слоты после анализа канала.</i>"""

SETUP_JITTER_PROMPT = """<b>Шаг 5 из 6 · Рандомизация времени</b>

Сдвигать время публикации на <b>±7–23 минуты</b> от указанного?
Так посты выглядят естественнее, не как по будильнику.

Выберите вариант:"""

SETUP_COMPETITORS_INTRO = """<b>Шаг 6 из 6 · Похожие каналы</b>

Источники для «Из трендов». Можно удалить лишнее, добавить свои или найти автоматически.

Нажмите <b>✅ Готово</b>, когда список устроит."""


def is_skip(text: str | None) -> bool:
    return (text or "").strip().lower() in SKIP_TOKENS


async def start_setup_wizard(
    target: Message | CallbackQuery,
    state: FSMContext,
    channel: Channel,
) -> None:
    await state.update_data(channel_id=channel.id, competitors_source="onboarding")
    await state.set_state(OnboardingStates.setup_description)
    text = SETUP_INTRO + SETUP_DESCRIPTION_PROMPT
    if isinstance(target, CallbackQuery):
        await reply_callback(target, state, text)
    else:
        await reply_message(target, state, text)


async def go_to_watermark_step(target: Message | CallbackQuery, state: FSMContext) -> None:
    await state.set_state(OnboardingStates.setup_watermark)
    if isinstance(target, CallbackQuery):
        await reply_callback(target, state, SETUP_WATERMARK_PROMPT)
    else:
        await reply_message(target, state, SETUP_WATERMARK_PROMPT)


async def go_to_footer_step(target: Message | CallbackQuery, state: FSMContext) -> None:
    await state.set_state(OnboardingStates.setup_footer)
    if isinstance(target, CallbackQuery):
        await reply_callback(target, state, SETUP_FOOTER_PROMPT)
    else:
        await reply_message(target, state, SETUP_FOOTER_PROMPT)


async def go_to_slots_step(target: Message | CallbackQuery, state: FSMContext) -> None:
    await state.set_state(OnboardingStates.setup_slots)
    if isinstance(target, CallbackQuery):
        await reply_callback(target, state, SETUP_SLOTS_PROMPT)
    else:
        await reply_message(target, state, SETUP_SLOTS_PROMPT)


async def go_to_jitter_step(target: Message | CallbackQuery, state: FSMContext) -> None:
    await state.set_state(OnboardingStates.setup_jitter)
    if isinstance(target, CallbackQuery):
        await reply_callback(target, state, SETUP_JITTER_PROMPT, reply_markup=onboarding_jitter_kb())
    else:
        await reply_message(target, state, SETUP_JITTER_PROMPT, reply_markup=onboarding_jitter_kb())


async def go_to_competitors_step(
    target: Message | CallbackQuery,
    state: FSMContext,
    channel_id: int,
    usernames: list[str],
) -> None:
    await state.set_state(OnboardingStates.reviewing_competitors)
    hint = SETUP_COMPETITORS_INTRO + "\n\n" + (SOURCES_HINT_EMPTY if not usernames else SOURCES_HINT)
    kb = onboarding_competitors_kb(usernames, channel_id)
    if isinstance(target, CallbackQuery):
        await reply_callback(target, state, hint, reply_markup=kb)
    else:
        await reply_message(target, state, hint, reply_markup=kb)


def format_setup_complete(channel: Channel, *, usernames_count: int) -> str:
    jitter = "вкл (±7–23 мин)" if channel.schedule_jitter_enabled else "выкл"
    slots = "не заданы"
    if channel.smart_timing_slots:
        slots = ", ".join(s["time"] for s in channel.smart_timing_slots if isinstance(s, dict)) + " МСК"
    wm = channel.watermark_text or ("логотип ✓" if channel.watermark_logo_path else "нет")
    footer = "нет"
    if channel.footer_text:
        plain = channel.footer_text[:60].replace("\n", " ")
        footer = plain + ("…" if len(channel.footer_text) > 60 else "")

    magic_note = ""
    if channel.magic_onboarding_done and channel.writing_style:
        magic_note = f"\n\n✍️ <b>Стиль из анализа:</b>\n{channel.writing_style[:300]}"

    return (
        "🎉 <b>Настройка канала завершена!</b>\n\n"
        f"<b>Тематика:</b> {(channel.description or '—')[:200]}\n"
        f"<b>Вотермарка:</b> {wm}\n"
        f"<b>Подпись:</b> {footer}\n"
        f"<b>Слоты:</b> {slots}\n"
        f"<b>Рандом времени:</b> {jitter}\n"
        f"<b>Похожие каналы:</b> {usernames_count}\n"
        f"{magic_note}\n\n"
        "Всё можно изменить в <b>⚙️ Настройки</b>. Приятной работы!"
    )


WATERMARKS_DIR = Path("uploads/watermarks")
