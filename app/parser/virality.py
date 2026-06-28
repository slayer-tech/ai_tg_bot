from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass
class PostMetrics:
    views: int
    reactions: int
    subscribers: int | None = None

    @property
    def raw_engagement(self) -> float:
        return float(self.views + self.reactions)

    @property
    def engagement_score(self) -> float:
        if self.subscribers and self.subscribers > 0:
            return (self.views / self.subscribers) + self.reactions
        return self.raw_engagement


def compute_channel_average(scores: list[float]) -> float:
    if not scores:
        return 0.0
    return sum(scores) / len(scores)


def is_bot_inflated(score: float, channel_avg: float, *, multiplier: float = 3.0) -> bool:
    """Подозрительно высокий ER относительно среднего по каналу — вероятная накрутка."""
    if channel_avg <= 0:
        return False
    return score >= channel_avg * multiplier


def engagement_velocity(engagement: float, published_at: datetime | None) -> float:
    """Охват в час: свежие виральные посты выше старых с накопленными просмотрами."""
    if not published_at:
        return engagement
    if published_at.tzinfo is None:
        published_at = published_at.replace(tzinfo=timezone.utc)
    age_hours = max((datetime.now(timezone.utc) - published_at).total_seconds() / 3600, 1.0)
    return engagement / age_hours


def rank_posts(
    posts: list[tuple[object, float]],
    channel_avg: float,
    *,
    bot_multiplier: float = 3.0,
) -> list[tuple[object, float]]:
    """Сортировка по ER; отсекаем только явную накрутку (> avg × 3)."""
    filtered = [
        (post, score)
        for post, score in posts
        if not is_bot_inflated(score, channel_avg, multiplier=bot_multiplier)
    ]
    filtered.sort(key=lambda x: x[1], reverse=True)
    return filtered
