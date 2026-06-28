"""Парсинг → parsed_candidates → дедуп (3 уровня) → DeepSeek → ранжирование → слоты."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.deepseek import DeepSeekClient
from app.admin_bot.channel_service import is_channel_operational
from app.autopilot.dedup import CandidatePost, content_hash, deduplicate_candidates, extract_entities
from app.autopilot.limits import available_posts, get_owner_counters
from app.autopilot.service import MAX_SOURCE_CHANNELS, get_or_create_config
from app.autopilot.slots import build_slot_datetimes
from app.billing.subscriptions import is_subscription_active
from app.config import Settings
from app.database.models import (
    AutopilotConfig,
    AutopilotDedupEntry,
    AutopilotQueueItem,
    AutopilotQueueStatus,
    Channel,
    CompetitorSource,
    Draft,
    DraftStatus,
    ParsedCandidate,
    User,
)
from app.parser.filters import is_ad_post
from app.parser.source_fetcher import SourceFetcher
from app.parser.virality import engagement_velocity

logger = logging.getLogger(__name__)


async def _load_dedup_state(
    session: AsyncSession, channel_id: int
) -> tuple[set[str], list[set[str]], list[list[float]]]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=14)
    rows = (
        await session.execute(
            select(AutopilotDedupEntry).where(
                AutopilotDedupEntry.channel_id == channel_id,
                AutopilotDedupEntry.created_at >= cutoff,
            )
        )
    ).scalars().all()
    hashes = {r.content_hash for r in rows}
    entities = [set(r.entities or []) for r in rows]
    embeddings: list[list[float]] = []
    for r in rows:
        if r.embedding is not None:
            emb = r.embedding
            if hasattr(emb, "tolist"):
                embeddings.append(emb.tolist())
            elif isinstance(emb, list):
                embeddings.append(emb)

    own_drafts = (
        await session.scalars(
            select(Draft).where(
                Draft.channel_id == channel_id,
                Draft.status.in_(
                    [
                        DraftStatus.PENDING.value,
                        DraftStatus.APPROVED.value,
                        DraftStatus.SCHEDULED.value,
                        DraftStatus.PUBLISHED.value,
                    ]
                ),
                Draft.text.is_not(None),
            )
        )
    ).all()
    for draft in own_drafts:
        if not draft.text:
            continue
        h = content_hash(draft.text)
        if h in hashes:
            continue
        hashes.add(h)
        entities.append(extract_entities(draft.text))

    return hashes, entities, embeddings


def _rank_by_velocity(posts: list[CandidatePost]) -> list[CandidatePost]:
    return sorted(
        posts,
        key=lambda p: engagement_velocity(p.er_score, p.published_at),
        reverse=True,
    )


def _select_diverse_sources(posts: list[CandidatePost], need: int) -> list[CandidatePost]:
    """Round-robin по источникам — один канал не забирает все слоты."""
    if need <= 0 or not posts:
        return []
    by_source: dict[str, list[CandidatePost]] = {}
    for post in posts:
        key = post.source_username or "_unknown"
        by_source.setdefault(key, []).append(post)

    result: list[CandidatePost] = []
    sources = list(by_source.keys())
    idx = 0
    guard = 0
    while len(result) < need and guard < need * max(len(sources), 1) * 3:
        src = sources[idx % len(sources)]
        bucket = by_source.get(src) or []
        if bucket:
            result.append(bucket.pop(0))
        idx += 1
        guard += 1
        if not any(by_source.values()):
            break
    return result


def _fetch_window_days(config: AutopilotConfig) -> int:
    """Окно парсинга привязано к горизонту генерации (1–2 дня → свежий контент)."""
    return min(7, max(config.generation_days + 1, 2))


async def _filter_ads_deepseek(deepseek: DeepSeekClient, posts: list[CandidatePost]) -> list[CandidatePost]:
    if not posts:
        return []
    payload = [{"id": i, "text": (p.text or "")[:2500]} for i, p in enumerate(posts)]
    classified = await deepseek.classify_ads(payload)
    ad_ids = {int(x["id"]) for x in classified if x.get("is_ad") is True}
    return [p for i, p in enumerate(posts) if i not in ad_ids and not is_ad_post(p.text)]


async def _ensure_queue_slots(
    session: AsyncSession,
    config: AutopilotConfig,
    channel: Channel,
    owner: User,
) -> int:
    existing = {
        to_key(item.scheduled_at)
        for item in (
            await session.scalars(
                select(AutopilotQueueItem).where(
                    AutopilotQueueItem.channel_id == channel.id,
                    AutopilotQueueItem.status.in_(
                        [
                            AutopilotQueueStatus.PENDING.value,
                            AutopilotQueueStatus.GENERATING.value,
                            AutopilotQueueStatus.READY.value,
                        ]
                    ),
                )
            )
        ).all()
    }

    created = 0
    for scheduled_at, layer in build_slot_datetimes(
        config,
        days_ahead=config.generation_days,
        jitter=config.schedule_jitter_enabled,
    ):
        key = to_key(scheduled_at)
        if key in existing:
            continue
        session.add(
            AutopilotQueueItem(
                channel_id=channel.id,
                owner_id=owner.id,
                scheduled_at=scheduled_at,
                generation_layer=layer,
                status=AutopilotQueueStatus.PENDING.value,
            )
        )
        existing.add(key)
        created += 1
    return created


def to_key(dt: datetime) -> str:
    from app.scheduler.timing import to_msk

    return to_msk(dt).strftime("%Y-%m-%d %H:%M")


async def _store_candidates(session: AsyncSession, channel_id: int, posts: list[CandidatePost]) -> None:
    for p in posts:
        existing = await session.scalar(
            select(ParsedCandidate).where(
                ParsedCandidate.channel_id == channel_id,
                ParsedCandidate.source_chat_id == p.source_chat_id,
                ParsedCandidate.source_message_id == p.source_message_id,
            )
        )
        if existing:
            continue
        session.add(
            ParsedCandidate(
                channel_id=channel_id,
                source_username=p.source_username,
                source_chat_id=p.source_chat_id,
                source_message_id=p.source_message_id,
                raw_text=p.text,
                er_score=p.er_score,
                media_type=p.media_type,
                media_paths=list(p.media_paths or []),
            )
        )


async def run_autopilot_pipeline(
    session: AsyncSession,
    channel: Channel,
    *,
    settings: Settings,
    fetcher: SourceFetcher,
    deepseek: DeepSeekClient,
) -> int:
    config = await get_or_create_config(session, channel.id)
    if not config.enabled or config.paused:
        return 0
    if not is_channel_operational(channel):
        return 0

    owner = await session.get(User, channel.owner_id)
    if not owner:
        return 0

    if not await is_subscription_active(session, owner.id):
        config.paused = True
        return 0

    counters = await get_owner_counters(session, owner, settings)
    if available_posts(counters, settings) <= 0:
        config.paused = True
        return 0

    await _ensure_queue_slots(session, config, channel, owner)

    sources = (
        await session.scalars(
            select(CompetitorSource.source_username).where(
                CompetitorSource.channel_id == channel.id,
                CompetitorSource.is_active.is_(True),
            )
        )
    ).all()[:MAX_SOURCE_CHANNELS]
    if not sources:
        return 0

    fetch_days = _fetch_window_days(config)
    candidates: list[CandidatePost] = []
    for username in sources:
        for post in await fetcher.fetch_channel(username, days=fetch_days):
            if not post.text:
                continue
            candidates.append(
                CandidatePost(
                    source_chat_id=post.source_chat_id,
                    source_message_id=post.source_message_id,
                    text=post.text,
                    er_score=post.er_score,
                    media_type=post.media_type,
                    media_paths=list(post.media_paths or []),
                    source_username=post.source_username,
                    published_at=post.published_at,
                )
            )

    await _store_candidates(session, channel.id, candidates)

    known_hashes, known_entities, known_embeddings = await _load_dedup_state(session, channel.id)
    deduped = deduplicate_candidates(
        candidates,
        known_hashes=known_hashes,
        known_entities=known_entities,
        known_embeddings=known_embeddings,
        settings=settings,
    )
    filtered = await _filter_ads_deepseek(deepseek, deduped)
    ranked = _rank_by_velocity(filtered)

    avail = available_posts(counters, settings)
    need = min(len(ranked), avail, config.posts_per_day * config.generation_days)
    selected = _select_diverse_sources(ranked, need)

    pending_slots = (
        await session.scalars(
            select(AutopilotQueueItem)
            .where(
                AutopilotQueueItem.channel_id == channel.id,
                AutopilotQueueItem.status == AutopilotQueueStatus.PENDING.value,
                AutopilotQueueItem.source_text.is_(None),
                AutopilotQueueItem.draft_id.is_(None),
            )
            .order_by(AutopilotQueueItem.scheduled_at)
        )
    ).all()

    assigned = 0
    for slot, post in zip(pending_slots, selected, strict=False):
        h = content_hash(post.text)
        session.add(
            AutopilotDedupEntry(
                channel_id=channel.id,
                content_hash=h,
                entities=list(extract_entities(post.text)),
                er_score=post.er_score,
                embedding=post.embedding,
            )
        )
        slot.er_score = post.er_score
        slot.content_hash = h
        slot.source_chat_id = post.source_chat_id
        slot.source_message_id = post.source_message_id
        slot.source_text = post.text
        slot.media_type = post.media_type
        slot.media_paths = list(post.media_paths or [])
        assigned += 1

    config.last_pipeline_at = datetime.now(timezone.utc)
    await cleanup_old_dedup(session, channel.id)
    return assigned


async def cleanup_old_dedup(session: AsyncSession, channel_id: int) -> None:
    cutoff = datetime.now(timezone.utc) - timedelta(days=14)
    await session.execute(
        delete(AutopilotDedupEntry).where(
            AutopilotDedupEntry.channel_id == channel_id,
            AutopilotDedupEntry.created_at < cutoff,
        )
    )
