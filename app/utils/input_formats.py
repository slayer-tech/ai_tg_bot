"""Форматы ввода, подсказки и валидация для Telegram-бота."""

import re
from datetime import datetime, timedelta

from app.scheduler.timing import MSK, normalize_schedule_text, now_msk

# ── Подсказки при вводе ──────────────────────────────────────────────


def build_schedule_prompt() -> str:
    """Подсказка при планировании поста — с актуальным временем по МСК."""
    now = now_msk().strftime("%d.%m.%Y %H:%M")
    return f"""🕒 <b>Расписание</b>

Укажите дату и время по <b>Москве (МСК, UTC+3)</b>.
Это не ваше локальное время и не UTC.

<b>Сейчас по Москве:</b> <code>{now}</code>

<b>Формат:</b>
<code>ДД.ММ.ГГГГ ЧЧ:ММ</code>

<b>Примеры:</b>
<code>25.06.2026 15:30</code>
<code>01.12.2026 09:00</code>

<i>Точки в дате, пробел перед временем. Часы 00–23, минуты 00–59.</i>"""


# Статическая версия для импортов, где не нужен «сейчас»
SCHEDULE_PROMPT = build_schedule_prompt()

SLOTS_PROMPT = """🕒 <b>Слоты публикации</b>

Время по <b>Москве (МСК, UTC+3)</b>, через запятую.
Это не ваше локальное время и не UTC.

<b>Формат:</b>
<code>ЧЧ:ММ,ЧЧ:ММ,ЧЧ:ММ</code>

<b>Примеры:</b>
<code>12:00,16:00,19:00</code>
<code>09:30, 14:00, 21:15</code>

<i>Можно с пробелами после запятой. До 12 слотов в сутки.</i>"""

URL_PROMPT = """🔗 <b>Кнопка под постом</b>

Пришлите ссылку, на которую будет вести кнопка.

<b>Формат:</b> URL или Telegram-канал

<b>Примеры:</b>
<code>https://example.com</code>
<code>example.com</code>
<code>@mychannel</code>
<code>t.me/mychannel</code>"""

BUTTON_TEXT_INPUT_PROMPT = """Текст на кнопке — до 64 символов.

Или отправьте <code>/auto</code> — бот подберёт текст автоматически."""

# ── Сообщения об ошибках ─────────────────────────────────────────────

SCHEDULE_ERROR = """❌ <b>Неверная дата или время</b>

<b>Нужный формат (по Москве, МСК):</b>
<code>ДД.ММ.ГГГГ ЧЧ:ММ</code>

<b>Пример:</b>
<code>25.06.2026 15:30</code>

Проверьте:
• день и месяц через <b>точку</b> (не <code>25/06/2026</code>)
• между датой и временем — <b>пробел</b>
• время по <b>Москве (МСК, UTC+3)</b>, не UTC и не ваш часовой пояс"""


def build_schedule_past_error() -> str:
    now = now_msk().strftime("%d.%m.%Y %H:%M")
    return f"""❌ <b>Это время уже прошло по Москве</b>

Сейчас по МСК: <code>{now}</code>

Укажите дату и время <b>в будущем</b> (Москва, UTC+3).

<b>Формат:</b>
<code>ДД.ММ.ГГГГ ЧЧ:ММ</code>

<b>Пример:</b>
<code>25.06.2026 15:30</code>"""


SCHEDULE_PAST_ERROR = build_schedule_past_error()

SLOTS_ERROR = """❌ <b>Неверный формат слотов</b>

<b>Нужный формат (по Москве, МСК):</b>
<code>ЧЧ:ММ,ЧЧ:ММ,ЧЧ:ММ</code>

<b>Примеры:</b>
<code>12:00,16:00,19:00</code>
<code>09:30, 14:00</code>

Каждый слот — часы и минуты через двоеточие (00:00 – 23:59), время по <b>МСК (UTC+3)</b>."""

URL_ERROR = """❌ <b>Некорректная ссылка</b>

<b>Примеры правильного ввода:</b>
<code>https://example.com</code>
<code>example.com</code>
<code>@channel</code>
<code>t.me/channel</code>"""

BUTTON_TEXT_ERROR = """❌ <b>Пустой или слишком длинный текст</b>

Текст кнопки — от 1 до 64 символов.
Или отправьте <code>/auto</code> для автогенерации."""

MODE_ERROR = """❌ <b>Команда устарела</b>

Режим <code>/mode</code> больше не используется. Для автопубликации — <b>🚀 Autopilot</b> в меню."""

SLOTS_CMD_ERROR = """❌ <b>Неверная команда слотов</b>

<b>Формат (по Москве, МСК, UTC+3):</b>
<code>/slots 12:00,16:00,19:00</code>

Время через запятую, московское."""

WATERMARK_CMD_ERROR = """❌ <b>Неверная команда</b>

<b>Формат:</b>
<code>/watermark @mychannel</code>

Или: Настройки → Вотермарка → текст или логотип."""

HELP_FORMATS_TEXT = """📋 <b>Форматы ввода</b>

Все даты и время — по <b>Москве (МСК, UTC+3)</b>.
Бот всегда проверяет ввод по московскому времени, не по UTC.

<b>🕒 Публикация поста</b>
<code>ДД.ММ.ГГГГ ЧЧ:ММ</code>
Пример: <code>25.06.2026 15:30</code>

<b>🕒 Слоты канала</b>
<code>ЧЧ:ММ,ЧЧ:ММ</code> или команда:
<code>/slots 12:00,16:00,19:00</code>

<b>🔗 Кнопка под постом</b>
<code>https://site.ru</code> · <code>site.ru</code>
<code>@channel</code> · <code>t.me/channel</code>

<b>🏷 Вотермарка</b>
<code>/watermark @mychannel</code>
или текст / картинка в Настройках

<i>Бот проверит формат при вводе и подскажет, если что-то не так.</i>"""

_SLOT_RE = re.compile(r"^(\d{1,2}):(\d{2})$")
_MAX_SLOTS = 12


def parse_schedule_input(text: str) -> datetime:
    """Парсит ДД.ММ.ГГГГ ЧЧ:ММ как московское время (UTC+3)."""
    raw = normalize_schedule_text(text)
    if not raw:
        raise ValueError("empty")

    first = raw.split()[0]
    if "/" in first or "-" in first and "." not in first:
        raise ValueError("wrong separator")

    try:
        dt = datetime.strptime(raw, "%d.%m.%Y %H:%M")
    except ValueError:
        raise ValueError("bad format") from None

    scheduled = dt.replace(tzinfo=MSK)
    if scheduled < now_msk() - timedelta(minutes=1):
        raise ValueError("past")
    return scheduled


def schedule_error_message(exc: ValueError) -> str:
    if str(exc) == "past":
        return build_schedule_past_error()
    return SCHEDULE_ERROR


def parse_slots_input(text: str) -> list[str]:
    """Парсит слоты вида 12:00,16:00,19:00."""
    raw = (text or "").strip()
    if not raw:
        raise ValueError("empty")

    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if not parts:
        raise ValueError("empty")

    if len(parts) > _MAX_SLOTS:
        raise ValueError("too many")

    result: list[str] = []
    for part in parts:
        m = _SLOT_RE.match(part)
        if not m:
            raise ValueError(f"bad slot: {part}")
        hour, minute = int(m.group(1)), int(m.group(2))
        if hour > 23 or minute > 59:
            raise ValueError(f"bad range: {part}")
        result.append(f"{hour:02d}:{minute:02d}")
    return result


def slots_error_message(exc: ValueError) -> str:
    msg = str(exc)
    if msg.startswith("bad slot:"):
        slot = msg.split(":", 1)[1].strip()
        return (
            f"❌ Слот <code>{slot}</code> не распознан.\n\n"
            f"{SLOTS_ERROR}"
        )
    if msg.startswith("bad range:"):
        slot = msg.split(":", 1)[1].strip()
        return (
            f"❌ В слоте <code>{slot}</code> неверное время.\n\n"
            "Часы: <b>00–23</b>, минуты: <b>00–59</b>."
        )
    if msg == "too many":
        return f"❌ Слишком много слотов (максимум {_MAX_SLOTS}).\n\n{SLOTS_ERROR}"
    return SLOTS_ERROR
