"""Парсинг публичных Telegram-каналов через TGData.io API."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import aiohttp

from app.config import Settings
from app.parser.filters import is_ad_post, is_supported_media
from app.parser.virality import PostMetrics, compute_channel_average, is_bot_inflated, rank_posts

logger = logging.getLogger(__name__)


@dataclass
class TgdataMessage:
    source_chat_id: int
    source_message_id: int
    text: str | None
    created_at: datetime
    views: int
    forwards: int
    reactions: int
    media_type: str | None = None
    media_url: str | None = None


@dataclass
class ScrapedPost:
    source_chat_id: int
    source_message_id: int
    text: str | None
    media_type: str
    media_paths: list[str]
    metrics: PostMetrics
    grouped_ids: list[int]
    source_username: str = ""
    published_at: datetime | None = None


def _parse_dt(raw) -> datetime:
    if raw is None:
        return datetime.now(timezone.utc)
    if isinstance(raw, (int, float)):
        return datetime.fromtimestamp(raw, tz=timezone.utc)
    if isinstance(raw, str):
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            try:
                return parsedate_to_datetime(raw)
            except Exception:
                pass
    return datetime.now(timezone.utc)


def _normalize_username(username: str) -> str:
    return username.strip().lstrip("@").lower()


def _extract_messages(payload: object) -> list[dict]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if not isinstance(payload, dict):
        return []
    for key in ("messages", "items", "data", "results", "posts", "response"):
        val = payload.get(key)
        if isinstance(val, list):
            return [x for x in val if isinstance(x, dict)]
        if isinstance(val, dict):
            nested = _extract_messages(val)
            if nested:
                return nested
    return []


def _message_from_raw(raw: dict, *, fallback_chat_id: int) -> TgdataMessage | None:
    text = raw.get("text") or raw.get("message") or raw.get("body") or raw.get("snippet")
    if isinstance(text, str):
        text = text.strip() or None
    else:
        text = None

    msg_id = raw.get("id") or raw.get("message_id") or raw.get("post_id") or raw.get("msg_id")
    if msg_id is None:
        return None

    chat_id = raw.get("channel_id") or raw.get("chat_id") or raw.get("peer_id") or fallback_chat_id
    views = int(raw.get("views") or raw.get("viewsCount") or raw.get("view_count") or 0)
    forwards = int(raw.get("forwards") or raw.get("sharesCount") or raw.get("forward_count") or 0)
    reactions = int(raw.get("reactions") or raw.get("reactionsCount") or 0)
    media_type = raw.get("media_type") or raw.get("mediaType")
    media_url = raw.get("media_url") or raw.get("photo_url") or raw.get("image_url")
    if not media_type and media_url:
        media_type = "photo"

    return TgdataMessage(
        source_chat_id=int(chat_id),
        source_message_id=int(msg_id),
        text=text,
        created_at=_parse_dt(raw.get("date") or raw.get("created_at") or raw.get("published_at")),
        views=views,
        forwards=forwards,
        reactions=reactions,
        media_type=media_type,
        media_url=media_url,
    )


class TgdataClient:
    """Клиент TGData.io (RapidAPI или прямой REST)."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._session: aiohttp.ClientSession | None = None

    @property
    def enabled(self) -> bool:
        return bool(self.settings.tgdata_api_key)

    @property
    def is_ready(self) -> bool:
        return self.enabled

    async def _session_get(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.settings.tgdata_rapidapi_host:
            headers["X-RapidAPI-Key"] = self.settings.tgdata_api_key or ""
            headers["X-RapidAPI-Host"] = self.settings.tgdata_rapidapi_host
        else:
            headers["Authorization"] = f"Bearer {self.settings.tgdata_api_key}"
        return headers

    async def _request(self, method: str, path: str, **kwargs) -> object | None:
        if not self.enabled:
            logger.info("TGData API key not configured — parser returns empty")
            return None
        base = self.settings.tgdata_api_base.rstrip("/")
        url = f"{base}{path}"
        session = await self._session_get()
        try:
            async with session.request(
                method, url, headers=self._headers(), timeout=aiohttp.ClientTimeout(total=60), **kwargs
            ) as resp:
                if resp.status >= 400:
                    body = await resp.text()
                    logger.warning("TGData %s %s → %s: %s", method, path, resp.status, body[:300])
                    return None
                return await resp.json()
        except Exception as exc:
            logger.warning("TGData request failed %s %s: %s", method, path, exc)
            return None

    async def resolve_channel_meta(self, username: str) -> tuple[int | None, int | None]:
        """peer_id и число подписчиков (если API отдаёт)."""
        user = _normalize_username(username)
        peer_id: int | None = None
        subscribers: int | None = None
        for path in (
            f"/resolve?username={user}",
            f"/channel/resolve?username={user}",
            f"/v1/resolve?username={user}",
        ):
            data = await self._request("GET", path)
            if not isinstance(data, dict):
                continue
            payload = data.get("response") if isinstance(data.get("response"), dict) else data
            raw_peer = payload.get("peer_id") or payload.get("id") or payload.get("channel_id")
            if raw_peer is not None:
                peer_id = int(raw_peer)
            for key in ("subscribers", "members", "participants_count", "member_count"):
                val = payload.get(key)
                if val is not None:
                    try:
                        subscribers = int(val)
                    except (TypeError, ValueError):
                        pass
                    break
            if peer_id is not None:
                break
        if peer_id is None:
            digest = hashlib.sha256(user.encode()).hexdigest()
            peer_id = int(digest[:15], 16) % (10**12)
        return peer_id, subscribers

    async def resolve_peer_id(self, username: str) -> int | None:
        peer_id, _ = await self.resolve_channel_meta(username)
        return peer_id

    async def fetch_messages(
        self,
        username: str,
        *,
        limit: int = 50,
        days: int = 7,
        peer_id: int | None = None,
    ) -> list[TgdataMessage]:
        user = _normalize_username(username)
        if peer_id is None:
            peer_id, _ = await self.resolve_channel_meta(user)
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        collected: list[TgdataMessage] = []

        attempts: list[tuple[str, str, dict | None]] = [
            ("GET", f"/history?peer_id={peer_id}&limit={limit}", None),
            ("GET", f"/channel/{user}/messages?limit={limit}", None),
            ("GET", f"/channels/posts?channel=@{user}&limit={limit}", None),
            (
                "POST",
                "/search",
                {
                    "channelId": f"@{user}",
                    "limit": limit,
                    "days": days,
                },
            ),
            (
                "POST",
                "/v1/search",
                {
                    "searchTerm": "",
                    "channelId": f"@{user}",
                    "limit": limit,
                },
            ),
        ]

        for method, path, body in attempts:
            data = await self._request(method, path, json=body) if body else await self._request(method, path)
            if not data:
                continue
            for raw in _extract_messages(data):
                msg = _message_from_raw(raw, fallback_chat_id=peer_id or 0)
                if not msg or not msg.text:
                    continue
                if msg.created_at < cutoff:
                    continue
                collected.append(msg)
            if collected:
                break

        collected.sort(key=lambda m: m.created_at, reverse=True)
        return collected[:limit]

    async def scrape_channel(
        self,
        username: str,
        *,
        limit: int = 50,
        archive_days: int = 7,
        subscribers: int | None = None,
    ) -> list[ScrapedPost]:
        peer_id, resolved_subs = await self.resolve_channel_meta(username)
        if subscribers is None:
            subscribers = resolved_subs
        messages = await self.fetch_messages(username, limit=limit, days=archive_days, peer_id=peer_id)
        if not messages:
            return []

        scored: list[tuple[TgdataMessage, str, float]] = []
        for msg in messages:
            if is_ad_post(msg.text):
                continue
            media_type = msg.media_type or "text"
            if not is_supported_media(media_type if media_type != "text" else "photo") and not msg.text:
                continue
            if media_type == "text":
                media_type = "photo" if msg.media_url else "text"
            metrics = PostMetrics(msg.views, msg.reactions, subscribers)
            er = metrics.engagement_score
            if msg.forwards:
                er = (msg.views + msg.forwards * 3 + msg.reactions * 2) / max(msg.views, 1)
            scored.append((msg, media_type, er))

        if not scored:
            return []

        avg = compute_channel_average([s for _, _, s in scored])
        results: list[ScrapedPost] = []
        for msg, media_type, er in scored:
            if is_bot_inflated(er, avg):
                continue
            paths = [msg.media_url] if msg.media_url else []
            if media_type == "text" and not paths:
                media_type = "text"
            results.append(
                ScrapedPost(
                    source_chat_id=msg.source_chat_id,
                    source_message_id=msg.source_message_id,
                    text=msg.text,
                    media_type=media_type,
                    media_paths=paths,
                    metrics=PostMetrics(msg.views, msg.reactions, subscribers),
                    grouped_ids=[msg.source_message_id],
                    source_username=username,
                    published_at=msg.created_at,
                )
            )

        ranked = rank_posts([(p, p.metrics.engagement_score) for p in results], avg)
        return [p for p, _ in ranked]
