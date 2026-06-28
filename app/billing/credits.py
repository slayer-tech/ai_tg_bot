import logging
import secrets
import string

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.database.models import Channel, PromoCode, PromoRedemption, User, UserCounter

logger = logging.getLogger(__name__)


def _generate_code(length: int = 8) -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


class CreditsService:
    def __init__(self, settings: Settings):
        self.settings = settings

    def _channel_text_remaining(self, channel: Channel | None) -> int:
        if not channel:
            return self.settings.free_tier_text_posts
        return max(0, self.settings.free_tier_text_posts - (channel.text_credits_used or 0))

    def _channel_image_remaining(self, channel: Channel | None) -> int:
        if not channel:
            return self.settings.free_tier_image_posts
        return max(0, self.settings.free_tier_image_posts - (channel.image_credits_used or 0))

    def has_text_credit(self, user: User, channel: Channel | None = None) -> bool:
        if self.settings.free_trial_unlimited:
            return True
        if user.text_credits <= 0:
            return False
        if channel and self._channel_text_remaining(channel) <= 0:
            return False
        return True

    def has_image_credit(self, user: User, channel: Channel | None = None) -> bool:
        if self.settings.free_trial_unlimited:
            return True
        if user.image_credits <= 0:
            return False
        if channel and self._channel_image_remaining(channel) <= 0:
            return False
        return True

    def balance_text(self, user: User) -> str:
        if self.settings.free_trial_unlimited:
            return "безлимит (dev)"
        return str(user.text_credits)

    def no_credits_message(self, user: User, channel: Channel | None = None) -> str:
        if channel and (
            self._channel_text_remaining(channel) <= 0 or self._channel_image_remaining(channel) <= 0
        ):
            return (
                "❌ Бесплатный лимит для этого канала исчерпан.\n"
                "Повторная привязка канала к другому аккаунту не сбрасывает лимиты."
            )
        return (
            f"❌ Бесплатные посты закончились ({user.text_credits} текст / {user.image_credits} картинок).\n"
            "Оформите подписку или докупите пакет генераций."
        )

    async def consume_text(self, session: AsyncSession, user: User, channel: Channel | None = None) -> bool:
        if self.settings.free_trial_unlimited:
            return True
        if user.text_credits <= 0:
            return False
        if channel and self._channel_text_remaining(channel) <= 0:
            return False
        user.text_credits -= 1
        if channel:
            channel.text_credits_used = (channel.text_credits_used or 0) + 1
        counters = await session.get(UserCounter, user.id)
        if counters is not None and counters.posts_used < counters.posts_limit:
            counters.posts_used += 1
        await session.flush()
        return True

    async def consume_image(self, session: AsyncSession, user: User, channel: Channel | None = None) -> bool:
        if self.settings.free_trial_unlimited:
            return True
        if user.image_credits <= 0:
            return False
        if channel and self._channel_image_remaining(channel) <= 0:
            return False
        user.image_credits -= 1
        if channel:
            channel.image_credits_used = (channel.image_credits_used or 0) + 1
        counters = await session.get(UserCounter, user.id)
        if counters is not None and counters.images_used < counters.images_limit:
            counters.images_used += 1
        await session.flush()
        return True


class ReferralService:
    def __init__(self, settings: Settings | None = None):
        from app.config import get_settings

        self.settings = settings or get_settings()

    async def ensure_user(self, session: AsyncSession, user_id: int, username: str | None = None) -> User:
        from app.billing.subscriptions import ensure_user_billing

        user = await session.get(User, user_id)
        if user:
            if username and user.username != username:
                user.username = username
            await ensure_user_billing(session, user, self.settings)
            return user
        user = User(
            id=user_id,
            username=username,
            referral_code=_generate_code(10),
            text_credits=self.settings.free_tier_text_posts,
            image_credits=self.settings.free_tier_image_posts,
            free_trial=False,
        )
        session.add(user)
        await session.flush()
        from app.billing.subscriptions import ensure_user_billing

        await ensure_user_billing(session, user, self.settings)
        return user

    async def apply_referral(self, session: AsyncSession, user: User, referral_code: str) -> bool:
        if user.referred_by_id:
            return False
        referrer = await session.scalar(select(User).where(User.referral_code == referral_code))
        if not referrer or referrer.id == user.id:
            return False
        user.referred_by_id = referrer.id
        referrer.text_credits += 2
        referrer.image_credits += 1
        await session.flush()
        return True

    def referral_link(self, bot_username: str, code: str) -> str:
        return f"https://t.me/{bot_username}?start=ref_{code}"


class PromoService:
    async def redeem(self, session: AsyncSession, user: User, code: str) -> tuple[bool, str]:
        promo = await session.scalar(select(PromoCode).where(PromoCode.code == code, PromoCode.is_active.is_(True)))
        if not promo:
            return False, "Промокод не найден"
        if promo.max_uses is not None and promo.used_count >= promo.max_uses:
            return False, "Промокод исчерпан"

        existing = await session.scalar(
            select(PromoRedemption).where(
                PromoRedemption.user_id == user.id,
                PromoRedemption.promo_code_id == promo.id,
            )
        )
        if existing:
            return False, "Вы уже использовали этот промокод"

        user.text_credits += promo.text_bonus
        user.image_credits += promo.image_bonus
        promo.used_count += 1
        session.add(PromoRedemption(user_id=user.id, promo_code_id=promo.id))
        await session.flush()
        return True, f"Начислено: +{promo.text_bonus} текстов, +{promo.image_bonus} картинок"
