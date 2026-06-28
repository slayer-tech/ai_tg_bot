"""FastAPI dependencies."""

from __future__ import annotations

from typing import Annotated

from aiogram import Bot
from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import InitDataError, validate_init_data
from app.admin_bot.channel_service import get_active_channel
from app.billing.credits import ReferralService
from app.config import Settings, get_settings
from app.database import get_session_factory
from app.database.models import Channel, User


async def get_db_session() -> AsyncSession:
    factory = get_session_factory()
    async with factory() as session:
        yield session


async def get_current_user(
    authorization: Annotated[str | None, Header()] = None,
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> User:
    if not authorization or not authorization.lower().startswith("tma "):
        raise HTTPException(status_code=401, detail="Authorization: tma <initData> required")
    init_data = authorization[4:].strip()
    try:
        tg_user = validate_init_data(init_data, settings.bot_token)
    except InitDataError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc

    referrals = ReferralService(settings)
    user = await referrals.ensure_user(session, tg_user["id"], tg_user.get("username"))
    return user


async def get_bot(request: Request) -> Bot:
    bot = request.app.state.bot
    if bot is None:
        raise HTTPException(status_code=503, detail="Bot not available")
    return bot


async def get_active_channel_dep(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    bot: Bot = Depends(get_bot),
) -> Channel:
    channel = await get_active_channel(session, user.id, bot)
    if not channel:
        raise HTTPException(status_code=400, detail="No active channel. Connect one in the bot chat.")
    return channel
