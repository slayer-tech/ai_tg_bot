"""Слоты публикации autopilot по МСК."""

from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta

from app.autopilot.weekdays import is_day_enabled
from app.database.models import AutopilotConfig
from app.scheduler.timing import MSK, now_msk


def apply_autopilot_jitter(dt: datetime) -> datetime:
    """Сдвиг ±7–23 мин (по спецификации autopilot)."""
    offset = random.randint(7, 23)
    sign = random.choice((-1, 1))
    return dt + timedelta(minutes=sign * offset)


def build_slot_datetimes(
    config: AutopilotConfig,
    *,
    days_ahead: int,
    start: date | None = None,
    jitter: bool = True,
) -> list[tuple[datetime, int]]:
    """Возвращает (scheduled_at МСК, generation_layer). Завтра = layer 0."""
    if start is None:
        start = now_msk().date()
    tomorrow = start + timedelta(days=1)
    times = list(config.publish_times or [])[: config.posts_per_day]
    if not times:
        return []

    result: list[tuple[datetime, int]] = []
    for offset in range(days_ahead):
        day = tomorrow + timedelta(days=offset)
        if not is_day_enabled(config.weekday_mask, day):
            continue
        layer = offset
        for t in times:
            hour, minute = map(int, t.split(":"))
            dt = datetime.combine(day, time(hour, minute), tzinfo=MSK)
            if jitter and config.schedule_jitter_enabled:
                dt = apply_autopilot_jitter(dt)
            result.append((dt, layer))
    return sorted(result, key=lambda x: x[0])
