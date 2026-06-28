"""Единая точка парсинга каналов (TGData.io)."""

from __future__ import annotations

from app.config import Settings
from app.parser import registry
from app.parser.tgdata import ScrapedPost, TgdataClient, TgdataMessage


class ChannelParser:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._client = TgdataClient(settings)

    @property
    def is_ready(self) -> bool:
        return self._client.is_ready

    async def close(self) -> None:
        await self._client.close()

    async def scrape_channel(
        self,
        username: str,
        *,
        limit: int = 50,
        archive_days: int = 7,
    ) -> list[ScrapedPost]:
        return await self._client.scrape_channel(username, limit=limit, archive_days=archive_days)

    async def fetch_channel_posts(
        self,
        username: str,
        *,
        limit: int = 30,
        days: int = 7,
    ) -> list[TgdataMessage]:
        return await self._client.fetch_messages(username, limit=limit, days=days)

    load_sources = staticmethod(registry.load_sources)
    filter_unprocessed = staticmethod(registry.filter_unprocessed)
    mark_processed = staticmethod(registry.mark_processed)
