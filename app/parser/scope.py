"""Динамический объём парсинга на основе частоты постинга пользователя."""

from dataclasses import dataclass

from app.database.models import Channel


@dataclass(frozen=True)
class ParserScope:
    """
    Алгоритм:
    - posts_per_day берём из кол-ва слотов умного тайминга (/slots). Нет слотов → 1 пост/день.
    - channels_per_run: минимум 2 канала; +1 канал на каждые 2 доп. поста в день (макс. 6).
    - messages_per_channel: ~неделя ленты конкурента + запас (posts_per_day * 8 + 7), макс. 60.

    Примеры:
      1 пост/день → 2 канала × 15 сообщений
      3 поста/день → 3 канала × 31 сообщение
      5 постов/день → 4 канала × 47 сообщений
    """

    posts_per_day: int
    channels_per_run: int
    messages_per_channel: int

    @classmethod
    def from_channel(cls, channel: Channel, total_sources: int) -> ParserScope:
        slots = channel.smart_timing_slots or []
        posts_per_day = max(1, len(slots)) if slots else 1

        extra = max(0, posts_per_day - 1)
        channels_per_run = min(total_sources, min(6, 2 + extra // 2))

        messages_per_channel = min(60, max(15, posts_per_day * 8 + 7))

        return cls(
            posts_per_day=posts_per_day,
            channels_per_run=max(1, channels_per_run),
            messages_per_channel=messages_per_channel,
        )
