"""Fetch постов для autopilot и трендов — только TGData.io."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.config import Settings
from app.parser.channel_parser import ChannelParser
from app.parser.tgdata import ScrapedPost
from app.parser.virality import compute_channel_average, is_bot_inflated


@dataclass
class SourcePost:
    source_chat_id: int
    source_message_id: int
    text: str
    er_score: float
    media_type: str | None
    media_paths: list[str]
    source_username: str
    published_at: datetime | None = None


class SourceFetcher:
    def __init__(self, settings: Settings, parser: ChannelParser):
        self.settings = settings
        self.parser = parser

    async def close(self) -> None:
        await self.parser.close()

    async def fetch_channel(self, username: str, *, days: int = 7) -> list[SourcePost]:
        if not self.parser.is_ready:
            return []
        posts: list[ScrapedPost] = await self.parser.scrape_channel(
            username, limit=50, archive_days=days
        )
        if not posts:
            raw = await self.parser.fetch_channel_posts(username, limit=50, days=days)
            scored: list[tuple[object, float]] = []
            for msg in raw:
                if not msg.text:
                    continue
                er = float(msg.views + msg.forwards * 3 + msg.reactions * 2)
                if msg.views > 0:
                    er /= msg.views
                scored.append((msg, er))
            avg = compute_channel_average([s for _, s in scored])
            result: list[SourcePost] = []
            for msg, er in scored:
                if is_bot_inflated(er, avg):
                    continue
                result.append(
                    SourcePost(
                        source_chat_id=msg.source_chat_id,
                        source_message_id=msg.source_message_id,
                        text=msg.text,
                        er_score=er,
                        media_type=msg.media_type,
                        media_paths=[msg.media_url] if msg.media_url else [],
                        source_username=username,
                        published_at=msg.created_at,
                    )
                )
            result.sort(key=lambda p: p.er_score, reverse=True)
            return result

        return [
            SourcePost(
                source_chat_id=p.source_chat_id,
                source_message_id=p.source_message_id,
                text=p.text or "",
                er_score=p.metrics.engagement_score,
                media_type=p.media_type,
                media_paths=list(p.media_paths or []),
                source_username=username,
                published_at=p.published_at,
            )
            for p in posts
            if p.text
        ]
