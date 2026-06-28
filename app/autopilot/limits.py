"""Лимиты autopilot через user_counters (спека)."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.subscriptions import ensure_user_billing, posts_available
from app.config import Settings
from app.database.models import Channel, User, UserCounter


async def get_owner_counters(
    session: AsyncSession, user: User, settings: Settings
) -> UserCounter:
    return await ensure_user_billing(session, user, settings)


def monthly_post_limit(counters: UserCounter | None, settings: Settings) -> int:
    if settings.free_trial_unlimited:
        return 10_000
    return counters.posts_limit if counters else settings.free_tier_text_posts


def posts_used(counters: UserCounter | None) -> int:
    return counters.posts_used if counters else 0


def available_posts(counters: UserCounter | None, settings: Settings) -> int:
    return posts_available(counters, settings)


def max_generation_days(
    posts_per_day: int,
    *,
    available: int,
    cap: int = 30,
) -> int:
    if posts_per_day <= 0:
        return 0
    return min(cap, available // posts_per_day)


def warn_posts_per_day(posts_per_day: int, monthly_limit: int) -> str | None:
    if posts_per_day <= 0 or monthly_limit <= 0:
        return None
    days_until_exhaust = monthly_limit // posts_per_day
    if days_until_exhaust >= 30:
        return None
    recommended = max(1, monthly_limit // 30)
    return (
        f"При <b>{posts_per_day}</b> пост(ов)/день лимит <b>{monthly_limit}</b> постов "
        f"закончится примерно за <b>{days_until_exhaust}</b> дн.\n"
        f"Рекомендуем: <b>{recommended}</b> пост(ов)/день (~30 дней)."
    )
