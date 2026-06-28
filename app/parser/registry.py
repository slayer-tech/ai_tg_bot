"""Реестр обработанных постов и загрузка источников."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import CompetitorSource, ParsedPost, ParsedPostStatus
from app.parser.tgdata import ScrapedPost


async def load_sources(session: AsyncSession, channel_id: int) -> list[str]:
    rows = (
        await session.scalars(
            select(CompetitorSource.source_username).where(
                CompetitorSource.channel_id == channel_id,
                CompetitorSource.is_active.is_(True),
            )
        )
    ).all()
    return list(rows)[:10]


async def filter_unprocessed(
    session: AsyncSession,
    channel_id: int,
    posts: list[ScrapedPost],
) -> list[ScrapedPost]:
    if not posts:
        return []
    stmt = select(ParsedPost.source_chat_id, ParsedPost.source_message_id).where(
        ParsedPost.channel_id == channel_id,
        ParsedPost.status == ParsedPostStatus.PROCESSED.value,
    )
    processed = set((await session.execute(stmt)).all())
    return [p for p in posts if (p.source_chat_id, p.source_message_id) not in processed]


async def mark_processed(session: AsyncSession, channel_id: int, post: ScrapedPost) -> None:
    existing = await session.scalar(
        select(ParsedPost).where(
            ParsedPost.channel_id == channel_id,
            ParsedPost.source_chat_id == post.source_chat_id,
            ParsedPost.source_message_id == post.source_message_id,
        )
    )
    if existing:
        existing.status = ParsedPostStatus.PROCESSED.value
        existing.processed_at = datetime.now(timezone.utc)
    else:
        session.add(
            ParsedPost(
                channel_id=channel_id,
                source_chat_id=post.source_chat_id,
                source_message_id=post.source_message_id,
                status=ParsedPostStatus.PROCESSED.value,
                virality_score=post.metrics.engagement_score,
                raw_text=post.text,
                media_type=post.media_type,
                media_paths=post.media_paths,
                processed_at=datetime.now(timezone.utc),
            )
        )
