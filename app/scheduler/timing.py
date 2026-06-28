import random
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

MSK = ZoneInfo("Europe/Moscow")
_MSK_SUFFIX_RE = re.compile(r"\s*(?:мск|msk|utc\+3)\s*$", re.IGNORECASE)


def now_msk() -> datetime:
    """Текущее время в Москве (UTC+3)."""
    return datetime.now(MSK)


def to_msk(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(MSK)


def normalize_schedule_text(text: str) -> str:
    """Убирает лишние пробелы и суффикс МСК из ввода пользователя."""
    raw = " ".join((text or "").strip().split())
    return _MSK_SUFFIX_RE.sub("", raw).strip()


def parse_schedule_input(text: str) -> datetime:
    """Парсит ДД.ММ.ГГГГ ЧЧ:ММ как московское время (UTC+3)."""
    from app.utils.input_formats import parse_schedule_input as _parse

    return _parse(text)


def apply_smart_jitter(
    scheduled: datetime,
    *,
    min_minutes: int = 7,
    max_minutes: int = 23,
    min_future_minutes: int = 2,
) -> datetime:
    """Сдвигает время на 7–23 мин, но не раньше чем через min_future_minutes от сейчас (МСК)."""
    scheduled = to_msk(scheduled)
    now = now_msk()
    earliest = now + timedelta(minutes=min_future_minutes)

    offset = random.randint(min_minutes, max_minutes)
    candidates = [
        scheduled + timedelta(minutes=offset),
        scheduled - timedelta(minutes=offset),
    ]
    valid = [dt for dt in candidates if dt >= earliest]
    if valid:
        return random.choice(valid)

    # Слишком близко к «сейчас» — только сдвиг вперёд
    forward = scheduled + timedelta(minutes=offset)
    if forward >= earliest:
        return forward

    # Запасной вариант: ближайшее допустимое время в будущем
    return max(scheduled, earliest)


def finalize_scheduled_time(scheduled: datetime, *, jitter_enabled: bool = True) -> datetime:
    """Опциональный джиттер + проверка, что время ещё в будущем по МСК."""
    scheduled = to_msk(scheduled)
    if jitter_enabled:
        scheduled = apply_smart_jitter(scheduled)

    earliest = now_msk() + timedelta(minutes=1)
    if scheduled < earliest:
        raise ValueError("past")
    return scheduled


def format_schedule_msk(dt: datetime) -> str:
    """Дата и время для сообщений пользователю."""
    return f"{to_msk(dt).strftime('%d.%m.%Y %H:%M')} МСК"


def format_time_msk(dt: datetime) -> str:
    return f"{to_msk(dt).strftime('%H:%M')} МСК"


def format_now_msk() -> str:
    return now_msk().strftime("%d.%m.%Y %H:%M")


def parse_time_slots(raw_slots: list[dict] | None) -> list[str]:
    if not raw_slots:
        return []
    return [s["time"] for s in raw_slots if isinstance(s, dict) and "time" in s]


def slots_for_day(base_date: datetime, times: list[str], *, jitter_enabled: bool = True) -> list[datetime]:
    """Строит слоты на день по московскому времени."""
    base_msk = to_msk(base_date)
    result: list[datetime] = []
    for t in times:
        hour, minute = map(int, t.split(":"))
        dt = base_msk.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if jitter_enabled:
            dt = apply_smart_jitter(dt)
        result.append(dt)
    return sorted(result)
