"""Списание лимитов: всегда с владельца канала (менеджер тратит лимиты owner)."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Channel, User


async def billing_user_for_channel(session: AsyncSession, channel: Channel) -> User | None:
    return await session.get(User, channel.owner_id)
