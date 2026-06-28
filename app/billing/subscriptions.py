"""Подписки, тарифы и user_counters по спецификации."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.database.models import (
    AutopilotConfig,
    Channel,
    Plan,
    Subscription,
    SubscriptionStatus,
    User,
    UserCounter,
)

logger = logging.getLogger(__name__)

DEFAULT_PLAN_CODE = "free"


async def ensure_default_plans(session: AsyncSession, settings: Settings) -> None:
    free = await session.scalar(select(Plan).where(Plan.code == DEFAULT_PLAN_CODE))
    if not free:
        session.add(
            Plan(
                code=DEFAULT_PLAN_CODE,
                name="Бесплатный",
                posts_limit=settings.free_tier_text_posts,
                images_limit=settings.free_tier_image_posts,
                channels_limit=3,
                managers_limit=2,
                price_rub=0,
            )
        )
        await session.flush()

    pro = await session.scalar(select(Plan).where(Plan.code == "pro"))
    if not pro:
        session.add(
            Plan(
                code="pro",
                name="Pro",
                posts_limit=90,
                images_limit=30,
                channels_limit=5,
                managers_limit=5,
                price_rub=990,
            )
        )
        await session.flush()


async def ensure_user_billing(session: AsyncSession, user: User, settings: Settings) -> UserCounter:
    await ensure_default_plans(session, settings)
    counters = await session.get(UserCounter, user.id)
    free_plan = await session.scalar(select(Plan).where(Plan.code == DEFAULT_PLAN_CODE))
    if not counters:
        posts_limit = free_plan.posts_limit if free_plan else settings.free_tier_text_posts
        images_limit = free_plan.images_limit if free_plan else settings.free_tier_image_posts
        counters = UserCounter(
            user_id=user.id,
            posts_limit=posts_limit,
            images_limit=images_limit,
            posts_used=max(0, settings.free_tier_text_posts - (user.text_credits or 0)),
            images_used=max(0, settings.free_tier_image_posts - (user.image_credits or 0)),
        )
        session.add(counters)
        await session.flush()

    sub = await session.scalar(select(Subscription).where(Subscription.user_id == user.id))
    if not sub and free_plan:
        now = datetime.now(timezone.utc)
        session.add(
            Subscription(
                user_id=user.id,
                plan_id=free_plan.id,
                status=SubscriptionStatus.ACTIVE.value,
                started_at=now,
                expires_at=now + timedelta(days=3650),
            )
        )
        await session.flush()
    return counters


async def is_subscription_active(session: AsyncSession, user_id: int) -> bool:
    sub = await session.scalar(select(Subscription).where(Subscription.user_id == user_id))
    if not sub:
        return True
    if sub.status != SubscriptionStatus.ACTIVE.value:
        return False
    return sub.expires_at > datetime.now(timezone.utc)


async def renew_subscription(session: AsyncSession, user_id: int, plan_code: str = "pro") -> Subscription | None:
    plan = await session.scalar(select(Plan).where(Plan.code == plan_code, Plan.is_active.is_(True)))
    if not plan:
        return None
    now = datetime.now(timezone.utc)
    sub = await session.scalar(select(Subscription).where(Subscription.user_id == user_id))
    if not sub:
        sub = Subscription(user_id=user_id, plan_id=plan.id)
        session.add(sub)
    sub.plan_id = plan.id
    sub.status = SubscriptionStatus.ACTIVE.value
    sub.started_at = now
    sub.expires_at = now + timedelta(days=30)

    counters = await session.get(UserCounter, user_id)
    if counters:
        counters.posts_used = 0
        counters.images_used = 0
        counters.posts_limit = plan.posts_limit
        counters.images_limit = plan.images_limit
        counters.channels_limit = plan.channels_limit
        counters.managers_limit = plan.managers_limit
    await session.flush()
    return sub


async def expire_subscriptions(session: AsyncSession, bot=None) -> int:
    now = datetime.now(timezone.utc)
    expired = (
        await session.scalars(
            select(Subscription).where(
                Subscription.status == SubscriptionStatus.ACTIVE.value,
                Subscription.expires_at <= now,
            )
        )
    ).all()
    count = 0
    for sub in expired:
        sub.status = SubscriptionStatus.EXPIRED.value
        count += 1
        channels = await session.scalars(select(Channel).where(Channel.owner_id == sub.user_id))
        for ch in channels:
            cfg = await session.scalar(select(AutopilotConfig).where(AutopilotConfig.channel_id == ch.id))
            if cfg and cfg.enabled:
                cfg.paused = True
                cfg.enabled = False
        if bot:
            try:
                await bot.send_message(
                    sub.user_id,
                    "⏹ <b>Подписка закончилась.</b> Автопилот остановлен. Продлите подписку для возобновления.",
                    parse_mode="HTML",
                )
            except Exception as exc:
                logger.warning("Notify subscription expired %s: %s", sub.user_id, exc)
    return count


def posts_available(counters: UserCounter | None, settings: Settings) -> int:
    if settings.free_trial_unlimited:
        return 10_000
    if not counters:
        return 0
    return max(0, counters.posts_limit - counters.posts_used)


async def consume_post(session: AsyncSession, owner_id: int, settings: Settings) -> bool:
    if settings.free_trial_unlimited:
        return True
    counters = await session.get(UserCounter, owner_id)
    if not counters or counters.posts_used >= counters.posts_limit:
        return False
    counters.posts_used += 1
    user = await session.get(User, owner_id)
    if user and user.text_credits > 0:
        user.text_credits -= 1
    await session.flush()
    return True


async def consume_image(session: AsyncSession, owner_id: int, settings: Settings) -> bool:
    if settings.free_trial_unlimited:
        return True
    counters = await session.get(UserCounter, owner_id)
    if not counters or counters.images_used >= counters.images_limit:
        return False
    counters.images_used += 1
    user = await session.get(User, owner_id)
    if user and user.image_credits > 0:
        user.image_credits -= 1
    await session.flush()
    return True
