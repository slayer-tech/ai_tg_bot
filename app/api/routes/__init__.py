"""REST API routes for Telegram Mini App."""

from __future__ import annotations

from datetime import date, datetime, timezone

from aiogram import Bot
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.calendar_ui import (
    build_day_text,
    build_week_text,
    count_scheduled_published,
    fetch_week_drafts,
    group_drafts_by_msk_date,
    monday_of,
    msk_today,
    week_dates,
)
from app.admin_bot.channel_service import (
    channel_label,
    get_active_channel,
    get_user_channels,
    set_active_channel,
)
from app.api.deps import get_active_channel_dep, get_bot, get_current_user, get_db_session
from app.autopilot.service import get_or_create_config, queue_stats
from app.billing.credits import CreditsService, ReferralService
from app.config import Settings, get_settings
from app.database.models import (
    AutopilotConfig,
    AutopilotQueueItem,
    Channel,
    CompetitorSource,
    Draft,
    DraftStatus,
    User,
)

router = APIRouter()


# --- Schemas ---


class ChannelOut(BaseModel):
    id: int
    title: str | None
    username: str | None
    is_bot_connected: bool
    is_owner: bool


class SettingsOut(BaseModel):
    footer: str | None
    watermark_text: str | None
    has_watermark_logo: bool
    schedule_jitter_enabled: bool
    slots: list[str]
    competitors_count: int
    description: str | None


class PatchFooter(BaseModel):
    footer_html: str | None = None


class PatchSlots(BaseModel):
    times: list[str]


class PatchJitter(BaseModel):
    enabled: bool


class PatchDescription(BaseModel):
    description: str


# --- Channels ---


@router.get("/me")
async def get_me(user: User = Depends(get_current_user)):
    return {
        "id": user.id,
        "username": user.username,
        "text_credits": user.text_credits,
        "image_credits": user.image_credits,
        "active_channel_id": user.active_channel_id,
    }


@router.get("/channels", response_model=list[ChannelOut])
async def list_channels(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    channels = await get_user_channels(session, user.id)
    return [
        ChannelOut(
            id=c.id,
            title=c.title,
            username=c.username,
            is_bot_connected=c.is_bot_connected,
            is_owner=c.owner_id == user.id,
        )
        for c in channels
    ]


@router.get("/channels/active")
async def get_active(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    bot: Bot = Depends(get_bot),
):
    channel = await get_active_channel(session, user.id, bot)
    if not channel:
        return {"channel": None}
    return {
        "channel": ChannelOut(
            id=channel.id,
            title=channel.title,
            username=channel.username,
            is_bot_connected=channel.is_bot_connected,
            is_owner=channel.owner_id == user.id,
        )
    }


@router.post("/channels/active/{channel_id}")
async def switch_channel(
    channel_id: int,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    bot: Bot = Depends(get_bot),
):
    channel = await set_active_channel(session, user.id, channel_id)
    if not channel:
        raise HTTPException(status_code=404, detail="Channel not found or not accessible")
    await session.commit()
    return {"ok": True, "channel_id": channel.id}


# --- Settings ---


@router.get("/settings", response_model=SettingsOut)
async def get_settings(
    channel: Channel = Depends(get_active_channel_dep),
    session: AsyncSession = Depends(get_db_session),
):
    slots: list[str] = []
    if channel.smart_timing_slots:
        slots = [s["time"] for s in channel.smart_timing_slots if isinstance(s, dict)]
    count = await session.scalar(
        select(func.count())
        .select_from(CompetitorSource)
        .where(CompetitorSource.channel_id == channel.id, CompetitorSource.is_active.is_(True))
    )
    return SettingsOut(
        footer=channel.footer_text,
        watermark_text=channel.watermark_text,
        has_watermark_logo=bool(channel.watermark_logo_path),
        schedule_jitter_enabled=channel.schedule_jitter_enabled,
        slots=slots,
        competitors_count=int(count or 0),
        description=channel.description,
    )


@router.patch("/settings/footer")
async def patch_footer(
    body: PatchFooter,
    channel: Channel = Depends(get_active_channel_dep),
    session: AsyncSession = Depends(get_db_session),
):
    channel.footer_text = body.footer_html
    await session.commit()
    return {"ok": True}


@router.patch("/settings/jitter")
async def patch_jitter(
    body: PatchJitter,
    channel: Channel = Depends(get_active_channel_dep),
    session: AsyncSession = Depends(get_db_session),
):
    channel.schedule_jitter_enabled = body.enabled
    await session.commit()
    return {"ok": True}


@router.patch("/settings/description")
async def patch_description(
    body: PatchDescription,
    channel: Channel = Depends(get_active_channel_dep),
    session: AsyncSession = Depends(get_db_session),
):
    channel.description = body.description.strip()
    await session.commit()
    return {"ok": True}


@router.get("/settings/competitors")
async def list_competitors(
    channel: Channel = Depends(get_active_channel_dep),
    session: AsyncSession = Depends(get_db_session),
):
    rows = (
        await session.scalars(
            select(CompetitorSource.source_username).where(
                CompetitorSource.channel_id == channel.id,
                CompetitorSource.is_active.is_(True),
            )
        )
    ).all()
    return {"usernames": list(rows)}


# --- Calendar ---


@router.get("/calendar/week")
async def calendar_week(
    monday: date | None = None,
    channel: Channel = Depends(get_active_channel_dep),
    session: AsyncSession = Depends(get_db_session),
):
    mon = monday or monday_of(msk_today())
    drafts = await fetch_week_drafts(session, channel.id, mon)
    grouped = group_drafts_by_msk_date(drafts)
    day_counts = {d.isoformat(): count_scheduled_published(grouped.get(d, [])) for d in week_dates(mon)}
    return {
        "monday": mon.isoformat(),
        "text": build_week_text(mon, drafts, channel_name=channel_label(channel)),
        "day_counts": day_counts,
        "drafts_by_day": {
            d.isoformat(): [{"id": dr.id, "status": dr.status, "text": (dr.text or "")[:120]} for dr in grouped.get(d, [])]
            for d in week_dates(mon)
        },
    }


@router.get("/calendar/day/{day}")
async def calendar_day(
    day: date,
    channel: Channel = Depends(get_active_channel_dep),
    session: AsyncSession = Depends(get_db_session),
):
    mon = monday_of(day)
    drafts = await fetch_week_drafts(session, channel.id, mon)
    grouped = group_drafts_by_msk_date(drafts)
    day_drafts = grouped.get(day, [])
    return {
        "day": day.isoformat(),
        "text": build_day_text(day, day_drafts),
        "drafts": [{"id": d.id, "status": d.status, "text": (d.text or "")[:200]} for d in day_drafts],
    }


# --- Drafts ---


@router.get("/drafts/{draft_id}")
async def get_draft(
    draft_id: int,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    draft = await session.get(Draft, draft_id)
    if not draft:
        raise HTTPException(status_code=404, detail="Draft not found")
    return {
        "id": draft.id,
        "status": draft.status,
        "text": draft.text,
        "media_paths": draft.media_paths or [],
        "scheduled_at": draft.scheduled_at.isoformat() if draft.scheduled_at else None,
        "autodelete_hours": draft.autodelete_hours,
    }


# --- Autopilot ---


@router.get("/autopilot")
async def get_autopilot(
    channel: Channel = Depends(get_active_channel_dep),
    session: AsyncSession = Depends(get_db_session),
):
    cfg = await get_or_create_config(session, channel.id)
    stats = await queue_stats(session, channel.id)
    return {
        "enabled": cfg.enabled,
        "paused": cfg.paused,
        "posts_per_day": cfg.posts_per_day,
        "weekday_mask": cfg.weekday_mask,
        "publish_times": cfg.publish_times or [],
        "generation_days": cfg.generation_days,
        "queue_stats": stats,
    }


@router.get("/autopilot/queue")
async def autopilot_queue(
    channel: Channel = Depends(get_active_channel_dep),
    session: AsyncSession = Depends(get_db_session),
):
    items = (
        await session.scalars(
            select(AutopilotQueueItem)
            .where(AutopilotQueueItem.channel_id == channel.id)
            .order_by(AutopilotQueueItem.scheduled_at)
            .limit(30)
        )
    ).all()
    return {
        "items": [
            {
                "id": i.id,
                "status": i.status,
                "scheduled_at": i.scheduled_at.isoformat() if i.scheduled_at else None,
                "has_draft": bool(i.draft_id),
            }
            for i in items
        ]
    }


@router.post("/autopilot/pause")
async def autopilot_pause(
    channel: Channel = Depends(get_active_channel_dep),
    session: AsyncSession = Depends(get_db_session),
):
    cfg = await get_or_create_config(session, channel.id)
    cfg.paused = True
    await session.commit()
    return {"ok": True}


@router.post("/autopilot/resume")
async def autopilot_resume(
    channel: Channel = Depends(get_active_channel_dep),
    session: AsyncSession = Depends(get_db_session),
):
    cfg = await get_or_create_config(session, channel.id)
    cfg.paused = False
    cfg.enabled = True
    await session.commit()
    return {"ok": True}


# --- Billing ---


@router.get("/billing")
async def billing(
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
):
    credits = CreditsService(settings)
    return {
        "text_credits": credits.balance_text(user),
        "image_credits": user.image_credits,
        "unlimited": settings.free_trial_unlimited,
    }
