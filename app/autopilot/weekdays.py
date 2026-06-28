"""Битовая маска дней недели (пн=1 … вс=64)."""

from __future__ import annotations

from datetime import date

MON, TUE, WED, THU, FRI, SAT, SUN = 1, 2, 4, 8, 16, 32, 64
ALL_DAYS_MASK = MON | TUE | WED | THU | FRI | SAT | SUN

WEEKDAY_LABELS = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
WEEKDAY_BITS = (MON, TUE, WED, THU, FRI, SAT, SUN)


def weekday_bit(d: date) -> int:
    return WEEKDAY_BITS[d.weekday()]


def is_day_enabled(mask: int, d: date) -> bool:
    return bool(mask & weekday_bit(d))


def toggle_day(mask: int, day_index: int) -> int:
    bit = WEEKDAY_BITS[day_index]
    return mask ^ bit if mask & bit else mask | bit


def format_weekday_mask(mask: int) -> str:
    enabled = [label for label, bit in zip(WEEKDAY_LABELS, WEEKDAY_BITS, strict=True) if mask & bit]
    return ", ".join(enabled) if enabled else "нет"
