"""Регистрация контента в dedup autopilot (тренды → не дублировать в автопилоте)."""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.autopilot.dedup import content_hash, extract_entities
from app.autopilot.embeddings import embed_text
from app.config import Settings, get_settings
from app.database.models import AutopilotDedupEntry


async def register_content_dedup(
    session: AsyncSession,
    channel_id: int,
    text: str,
    *,
    er_score: float = 0.0,
    settings: Settings | None = None,
) -> str | None:
    if not (text or "").strip():
        return None
    settings = settings or get_settings()
    h = content_hash(text)
    exists = await session.scalar(
        select(AutopilotDedupEntry.id).where(
            AutopilotDedupEntry.channel_id == channel_id,
            AutopilotDedupEntry.content_hash == h,
        )
    )
    if exists:
        return h

    embedding = None
    try:
        embedding = embed_text(text, settings=settings)
    except Exception:
        pass

    session.add(
        AutopilotDedupEntry(
            channel_id=channel_id,
            content_hash=h,
            entities=list(extract_entities(text)),
            er_score=er_score,
            embedding=embedding,
        )
    )
    await session.flush()
    return h


async def unregister_content_dedup(
    session: AsyncSession,
    channel_id: int,
    dedup_hash: str | None,
) -> None:
    if not dedup_hash:
        return
    await session.execute(
        delete(AutopilotDedupEntry).where(
            AutopilotDedupEntry.channel_id == channel_id,
            AutopilotDedupEntry.content_hash == dedup_hash,
        )
    )
    await session.flush()
